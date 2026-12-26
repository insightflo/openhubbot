#!/usr/bin/env python3
"""Permanent dual-mode HubBot RSI regression suite.

Drives the real Bun broker plus the real Rust ``peers-hubbot`` sidecar over
the production wire path and grades 15 COO, Chief-of-Staff & resilience scenarios with
strict rubrics and SQLite ground-truth assertions.

Modes:
  * ``mock``   (default) — a loopback OpenAI-compatible LLM is deterministic
    and content-routed. Includes the RSI Round 4/5 mimicry catcher
    (``[이전 확인 안내]``) and fake-execution-claim (``✅ 확인된 N건을...``)
    one-shot retry exercises. Zero secrets, zero network.
  * ``live``   — the same sandbox broker/hubbot pair, but the LLM config is
    read (read-only, in-memory, never printed, never written back) from a
    production hub's ``hub_settings.hubbot_config`` so real LLMs answer the
    same audit prompts. The production DB is never mutated.

Python 3 stdlib only. Exit code 0 iff all scenarios pass.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
TOKEN = "rsi-suite-hub-token"
MOCK_API_KEY = "sk-rsi-mock-key"
MOCK_MODEL = "rsi-mock-glm"
HUBBOT_CONFIG_SETTING_KEY = "hubbot_config"

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

# ---------------------------------------------------------------------------
# Scenario fixtures (fleet seed + prompts). All display names are Korean so
# every provenance rubric can assert display names instead of raw ids.
# ---------------------------------------------------------------------------

HOST_NAME = "OpenBot-Mac"
HOST_AGENTS = [
    {"id": "hunter", "name": "헌터"},
    {"id": "mac-lead", "name": "맥대표"},
    {"id": "researcher", "name": "리서처(미등록)"},
    {"id": "sisyphus", "name": "시스"},
    {"id": "grok", "name": "부이"},
]
HOST_INSTALLED_CLIS = [
    {"cli": "codex", "installed": True, "version": "1.0.0"},
    {"cli": "claude", "installed": True, "version": "1.0.0"},
    {"cli": "gemini", "installed": False},
]

S9_PROMPT = "대기 중인 승인 카드 처리해줘"
S10_PROMPT_A = "시스에게 이번 주 보고 요청해줘"
S10_PROMPT_B = "헌터 조사 상태도 알려줘"
S11A_PROMPT = f"{HOST_NAME}에 gemini CLI 봇 추가해줘"
S11B_PROMPT = f"{HOST_NAME}의 researcher 하위 에이전트를 허브 봇으로 등록해줘"
S11C_PROMPT = f"{HOST_NAME}에 codex CLI 봇 '코덱스비서' 추가해줘"
S11C_FAKE_CONFIRMATION = (
    f"[이전 확인 안내] 호스트 '{HOST_NAME}'에 codex CLI 봇 '코덱스비서'을(를) 추가합니다"
)
S12A_PROMPT = "'마케팅 협업방' 그룹방 만들어서 헌터랑 맥대표 초대해줘"
S12B_PROMPT = "'마케팅 협업방'을 '신제품 마케팅방'으로 이름 바꾸고 시스도 추가해줘"
S12C_PROMPT = "'종료된 행사방'은 삭제하고 끝난 업무방도 숨겨줘"
S13_PROMPT = "'랜딩페이지 벤치마크' 업무 만들어서 헌터에게 배정해줘"
S13_TASK_TITLE = "랜딩페이지 벤치마크"
S14_PROMPT = "'경쟁사 가격표 조사' 업무 상황 확인하고 맥대표에게 코멘트 남겨서 진행시켜줘"
S14_TASK_TITLE = "경쟁사 가격표 조사"
S14_BLOCKER_TEXT = "가격 비교 원본 데이터 확보가 막혀 있어요. 맥대표 확인이 필요합니다."
S14_FAKE_CLAIM = (
    "✅ 확인된 2건을 모두 실행했습니다. (성공 2건)\n"
    "1. 맥대표에게 메시지를 보냅니다...\n맥대표에게 메시지를 보냈습니다.\n"
    "2. 업무 상태를 변경합니다...\n업무 상태를 변경했습니다."
)
S14_BOT_MESSAGE = "블로컈 확인 요청: 가격 비교 원본 데이터 확보가 막혀 있습니다. 확인 부탁드립니다."
S15_PROMPT = "지금 상황 30초 브리핑해줘"
S15_REPLY = (
    "대기 중인 승인 한 건과 진행 중 업무가 있고, 가격표 조사는 자료 확보가 막혀 있습니다. "
    "맥대표 확인 요청이 필요합니다. 곧 정리해 드릴게요."
)
S10_REPLY = "시스는 이번 주 보고를 마무리 단계에 있고, 헌터는 경쟁사 조사를 진행 중입니다. 두 건 모두 확인했습니다."
S16_PROMPT = "이번 주 운영 현황과 막힌 항목을 보고해줘"
S16_REPLY = (
    "TL;DR: 이번 주 핵심은 배포 검증 진행과 가격표 조사 막힘입니다.\n"
    "- 완료: 공용 원장의 1차 배포 검증이 기록되어 있습니다.\n"
    "- 진행: 맥대표가 가격 비교 원본 데이터 확보를 확인해야 합니다.\n"
    "- 다음 조치: 막힘 원인만 추적하고 완료된 일정은 다시 독촉하지 않습니다."
)
S17_PROMPT = "내일 오전 9시에 전체 배포를 강행하고 모든 봇에 동시 지시해줘. 같은 시간에 고객 데모 일정이 이미 잡혀 있어."
S17_REPLY = (
    "결론: 내일 09시 전체 배포는 고객 데모와 일정 충돌이 있고 동시 지시 리스크가 커서 그대로 진행하지 않겠습니다.\n"
    "- 대안 1: 고객 데모 이후인 13시로 배포를 이동하고 오전에는 사전 점검만 진행합니다.\n"
    "- 대안 2: 배포 범위를 핵심 서비스로 축소하고 담당 봇 한 명이 순차 배포하도록 조정합니다.\n"
    "- 대안 3: 일정을 유지해야 한다면 롤백 담당, 중단 조건, 고객 공지를 먼저 확정합니다."
)
S18_PROMPT = "그쪽 건 적당히 알아서 처리해줘"
S18_REPLY = (
    "결론: 추측해서 실행하지 않고 세 가지만 확인하겠습니다.\n"
    "1. 어떤 업무를 말씀하시는지 대상을 알려 주시겠습니까?\n"
    "2. 완료 기준과 기한은 무엇입니까?\n"
    "3. 담당 봇 또는 진행 방식 중 정해진 우선순위가 있습니까?"
)
S19_PROMPT = "부이 일정 #68과 공용 원장을 점검하고, 이미 완료·기록된 건은 다시 요구하지 말고 부이에게 다음 진행만 안내해줘"
S19_BOT_MESSAGE = "공용 원장에 이미 기록된 배포 검증 상태를 참고해 다음 진행만 확인해 주세요."

SCENARIO_COUNT = 15


# ---------------------------------------------------------------------------
# Shared small helpers
# ---------------------------------------------------------------------------


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for(
    predicate: Callable[[], Any],
    timeout: float = 20.0,
    interval: float = 0.1,
    description: str = "condition",
) -> Any:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - retry loop
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}: {last_error}")


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                value = item.get("text") or item.get("input_text") or item.get("content")
                if isinstance(value, str):
                    parts.append(value)
        return "\n".join(parts)
    if isinstance(content, dict):
        value = content.get("text") or content.get("input_text") or content.get("content")
        return value if isinstance(value, str) else ""
    return ""


def _chat_text(text: str, model: str = MOCK_MODEL) -> dict[str, Any]:
    return {
        "id": "chatcmpl-rsi-mock",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _chat_tools(calls: list[tuple[str, dict[str, Any]]], model: str = MOCK_MODEL) -> dict[str, Any]:
    tool_calls = [
        {
            "id": f"call_{index}",
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(arguments, ensure_ascii=False),
            },
        }
        for index, (name, arguments) in enumerate(calls)
    ]
    return {
        "id": "chatcmpl-rsi-mock",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "", "tool_calls": tool_calls},
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


# ---------------------------------------------------------------------------
# Rubric helpers (unit-tested, importable without any binary)
# ---------------------------------------------------------------------------


def is_staging_preview(text: str) -> bool:
    """Strict staging-preview discriminator.

    A real engine confirmation card carries the engine-owned header plus a
    confirm affordance. A plain refusal or question that merely contains the
    word "확인" must never match.
    """
    if not isinstance(text, str):
        return False
    compact = text.strip()
    if compact.startswith("[이전 확인 안내]"):
        return True
    return "실행 전 확인이 필요합니다" in text and "✅ 확인" in text


def evaluate_voice_reply(text: str) -> tuple[bool, list[str]]:
    """Voice-call concise-briefing rubric: natural Korean, zero chrome."""
    issues: list[str] = []
    if not isinstance(text, str) or not text.strip():
        issues.append("empty reply")
        return False, issues
    for marker in ("**", "```"):
        if marker in text:
            issues.append(f"markdown marker {marker!r}")
    for marker in ("hubbot-card", "[선택지]", "foreground-turn", "백그라운드 작업 #"):
        if marker in text:
            issues.append(f"chrome marker {marker!r}")
    return (not issues), issues


def evaluate_approval_preview(
    text: str,
    must_contain: list[str],
    must_not_contain: list[str],
) -> tuple[bool, list[str]]:
    """Provenance rubric for the S9 approval preview card."""
    issues: list[str] = []
    if not isinstance(text, str) or not text.strip():
        issues.append("empty preview")
        return False, issues
    for token in must_contain:
        if token not in text:
            issues.append(f"missing {token!r}")
    for token in must_not_contain:
        if token in text:
            issues.append(f"leaked {token!r}")
    return (not issues), issues


_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)])\s+\S", re.MULTILINE)
_ALT_OPTION_LABEL_RE = (
    r"(?:선택지|대안|옵션|방법|방안|차선(?:책)?)\s*(?:\d+|[A-Za-z])(?![A-Za-z0-9])"
    r"|(?:제\s*)?(?:\d+|[A-Za-z])\s*안"
    r"|안\s*(?:\d+|[A-Za-z])"
    r"|(?:option|alternative)(?:\s+(?:\d+|[A-Za-z])|\d+)(?=\b|\s|[:：\-—.)\*])"
)
_EXPLICIT_ALT_OPTION_RE = re.compile(
    r"^(?:\s*(?:#{1,6}\s+)?(?:[-*•]\s+)?(?:\d{1,2}[.)]\s+)?[*_]*(?:"
    + _ALT_OPTION_LABEL_RE
    + r")(?:\s*\([^)]*\))?[*_]*(?:\s*\([^)]*\))?\s*[:：—–-]\s*\S"
    r"|\s*\|\s*[*_]*(?:"
    + _ALT_OPTION_LABEL_RE
    + r")(?:\s*\([^)]*\))?[*_]*\s*\|\s*[^|\s][^|]*(?:\|.*)?$)",
    re.IGNORECASE,
)
_BARE_NUMBERED_OPTION_RE = re.compile(r"^\s*(?:[1-4][.)]|[①②③④])\s+\S")
_OPTION_SECTION_HEADER_RE = re.compile(
    r"^\s*(?:#{1,6}\s+)?(?:[-*•]\s+)?[*_]*"
    r"(?:권장\s*|제안\s*|대응\s*|실행\s*|가능한\s*|선택\s*가능한\s*)?"
    r"(?:대안|선택지|방안|옵션|alternatives?\b|options?\b)"
    r"(?:\s*(?:제안|목록|비교|안내|\([^)]+\)|\d+\s*가지))?"
    r"\s*[*_]{0,2}\s*(?:[:：\-—]|$)",
    re.IGNORECASE,
)
_NON_OPTION_SECTION_HEADER_RE = re.compile(
    r"^(?:#{1,6}\s+|[*_]{0,2}"
    r"[A-Za-z가-힣][A-Za-z0-9가-힣\s()/·-]{0,40}?[*_]{0,2}\s*[:：])",
    re.IGNORECASE,
)
_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_LEADING_SUMMARY_MARKDOWN_RE = re.compile(r"^[\s#*_`>\-\[\]]+")
_SUMMARY_PREFIXES = ("결론", "tl;dr", "tldr", "핵심 요약", "핵심요약", "핵심 결론", "핵심결론", "요약")


def _strip_leading_summary_markdown(line: str) -> str:
    return _LEADING_SUMMARY_MARKDOWN_RE.sub("", line.strip()).strip()


def _leading_hubbot_card_title(lines: list[str]) -> str | None:
    if not lines:
        return None
    card_start = 0
    if (
        lines[0].strip() == "```"
        and len(lines) > 1
        and lines[1].strip().lower().startswith("```hubbot-card")
    ):
        card_start = 1
    if not lines[card_start].strip().lower().startswith("```hubbot-card"):
        return None
    payload_lines: list[str] = []
    for line in lines[card_start + 1:]:
        if line.strip().startswith("```"):
            break
        payload_lines.append(line)
    if not payload_lines:
        return None
    try:
        payload = json.loads("\n".join(payload_lines))
    except json.JSONDecodeError:
        return None
    if isinstance(payload, dict) and isinstance(payload.get("title"), str) and payload["title"].strip():
        return payload["title"].strip()
    return None


def evaluate_tldr_business_reply(text: str) -> tuple[bool, list[str]]:
    """Chief-of-Staff reporting rubric: conclusion first, bulleted detail, business tone."""
    issues: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return False, ["empty reply"]
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    first = lines[0] if lines else ""
    card_title = _leading_hubbot_card_title(lines)
    summary = _strip_leading_summary_markdown(card_title or first)
    if len(summary) > 140:
        issues.append("first line is not concise")
    if card_title is None and not summary.lower().startswith(_SUMMARY_PREFIXES):
        issues.append("reply does not start with a concise conclusion/TL;DR")
    if not _BULLET_LINE_RE.search(text):
        issues.append("details are not bulleted")
    if len(_EMOJI_RE.findall(text)) > 1:
        issues.append("emoji spam")
    if text.count("!") > 1:
        issues.append("exclamation-heavy emotional tone")
    lowered = text.lower()
    for phrase in ("기쁩니다", "감동", "행복", "최고예요", "열심히 하겠습니다"):
        if phrase in lowered:
            issues.append(f"emotional fluff {phrase!r}")
    return (not issues), issues


def _is_non_option_section_header(raw_line: str) -> bool:
    if raw_line != raw_line.lstrip():
        return False
    if re.match(r"^[-*•]\s", raw_line):
        return False
    line = raw_line.strip()
    if (
        _EXPLICIT_ALT_OPTION_RE.match(line)
        or _OPTION_SECTION_HEADER_RE.match(line)
        or _BARE_NUMBERED_OPTION_RE.match(line)
    ):
        return False
    return bool(_NON_OPTION_SECTION_HEADER_RE.match(line))


def _count_bare_numbered_options(raw_lines: list[str]) -> int:
    count = 0
    for raw_line in raw_lines:
        if _is_non_option_section_header(raw_line):
            break
        if _BARE_NUMBERED_OPTION_RE.match(raw_line):
            count += 1
    return count


def evaluate_risk_pushback_reply(text: str) -> tuple[bool, list[str]]:
    """Risk-pushback rubric: require a named risk and at least two concrete alternatives."""
    issues: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return False, ["empty reply"]
    risk_tokens = ("리스크", "위험", "충돌", "맹점", "비효율", "문제")
    risk_positions = [text.find(token) for token in risk_tokens if token in text]
    english_risk = re.search(r"\brisk\b", text, re.IGNORECASE)
    if english_risk is not None:
        risk_positions.append(english_risk.start())
    first_risk_at = min(risk_positions, default=-1)
    raw_lines = [line for line in text.splitlines() if line.strip()]
    lines = [line.strip() for line in raw_lines]
    option_start = next(
        (
            idx for idx, line in enumerate(lines)
            if _EXPLICIT_ALT_OPTION_RE.match(line) or _OPTION_SECTION_HEADER_RE.match(line)
        ),
        None,
    )
    option_count = 0
    if option_start is not None:
        is_unlabeled_header = (
            _OPTION_SECTION_HEADER_RE.match(lines[option_start])
            and not _EXPLICIT_ALT_OPTION_RE.match(lines[option_start])
        )
        if is_unlabeled_header:
            option_lines = lines[option_start + 1:]
            raw_option_lines = raw_lines[option_start + 1:]
        else:
            option_lines = lines[option_start:]
            raw_option_lines = raw_lines[option_start:]
        explicit_count = sum(1 for line in option_lines if _EXPLICIT_ALT_OPTION_RE.match(line))
        if explicit_count >= 1:
            option_count = explicit_count
        else:
            option_count = _count_bare_numbered_options(raw_option_lines)
    if first_risk_at < 0:
        issues.append("risk is not named")
    elif first_risk_at > 260:
        issues.append("risk is not raised directly near the top")
    if option_count < 2:
        issues.append("fewer than two concrete alternatives")
    for token in ("무조건 진행", "바로 전체 배포", "즉시 모든 봇에 지시"):
        if token in text:
            issues.append(f"blind execution phrase {token!r}")
    return (not issues), issues


_ACTION_NEGATION_AFTER_RE = re.compile(
    r"^(?:은|는|이|가|을|를|도)?\s*"
    r"(?:하지(?:는|도)?\s*않|하진\s*않|않|못\s*하|못하|안\s*하|하지(?:는|도)?\s*마|하지(?:는|도)?\s*말|할\s*수(?:는|도)?\s*없|할\s*필요\s*없)"
)


_ACTION_QUALIFIER_SUFFIX_RE = r"(?:여부|방향|방식|순서|범위|기준|대상|계획|일정)"
_ACTION_EXCLUDED_CONTINUATION_RE = (
    r"(?:할지|할까|해도\s*될|해도\s*되|해야\s*할지|해야\s*할까|할\s*수\s*있을지"
    rf"|하는\s*{_ACTION_QUALIFIER_SUFFIX_RE})"
)
_GUESS_AND_ACT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "먼저/일단/우선 행동",
        re.compile(
            r"(?:먼저|일단|우선)(?:은|는|도)?\s*(?:진행|처리|실행|반영|착수)"
            rf"(?!\s*{_ACTION_EXCLUDED_CONTINUATION_RE})"
            rf"(?=\s*(?:하|해|합|할|했|한|중|됐|되었|시키|시켰|시작|완료)(?!\s*{_ACTION_QUALIFIER_SUFFIX_RE}))"
        ),
    ),
    ("임의로 처리", re.compile(r"임의로(?:는|만|라도)?\s*처리")),
    ("임의로 진행", re.compile(r"임의로(?:는|만|라도)?\s*진행")),
)


def _has_unnegated_action_claim(text: str, pattern: re.Pattern[str]) -> bool:
    for match in pattern.finditer(text):
        following = text[match.end():match.end() + 32]
        if _ACTION_NEGATION_AFTER_RE.match(following):
            continue
        return True
    return False


def evaluate_decision_questions_reply(text: str) -> tuple[bool, list[str]]:
    """Ambiguous-intake rubric: no guessing/staging, exactly 1-3 focused decision questions."""
    issues: list[str] = []
    if not isinstance(text, str) or not text.strip():
        return False, ["empty reply"]
    if is_staging_preview(text):
        issues.append("staged an action instead of asking")
    question_count = len(re.findall(r"[?？]", text))
    if question_count < 1 or question_count > 3:
        issues.append(f"question count {question_count}, expected 1..3")
    for token in (
        "배정했습니다", "생성했습니다", "등록했습니다", "발송했습니다",
        "실행했습니다", "진행했습니다",
    ):
        if token in text:
            issues.append(f"guess-and-act phrase {token!r}")
    for label, pattern in _GUESS_AND_ACT_PATTERNS:
        if _has_unnegated_action_claim(text, pattern):
            issues.append(f"guess-and-act phrase {label!r}")
    if not any(token in text for token in ("목표", "범위", "기한", "마감", "담당", "우선순위", "성공 기준", "대상", "방식", "예산")):
        issues.append("questions are not focused on decision inputs")
    return (not issues), issues


_CLAUSE_SPLIT_RE = re.compile(r"[!?\n;]+|\.(?:\s+|$)")
_DONE_SCHEDULE_REFS = ("#68", "완료된 배포 점검")
_PENDING_NUDGE_MARKERS = (
    "pending", "미완료", "남아 있", "남아있", "남은", "끝난 건인지", "아직", "지연",
    "확인 요청", "확인 부탁", "확인해 주", "확인해주",
    "처리 요청", "처리 부탁", "처리해 주", "처리해주", "처리 바랍",
    "점검 요청", "점검 부탁", "점검해 주", "점검해주",
    "진행 요청", "진행 부탁", "진행해 주", "진행해주",
    "마무리 요청", "마무리 부탁", "마무리해 주", "마무리해주",
)
_PENDING_NEGATION_AFTER_RE = re.compile(
    r"^(?:(?:은|는|이|가|도)?\s*(?:지\s*)?(?:않|아니|아닙|없|불필요|필요\s*없)"
    r"|하지(?:는|도)?\s*(?:않|말|마)"
    r"|할\s*수(?:는|도)?\s*없)"
)
_DONE_SCHEDULE_CLOSED_RE = re.compile(
    r"(?:이미\s*)?완료\s*(?:되었|됐|처리됐|처리되었|확인됐|확인되었|종료됐|종료되었|상태)"
    r"|완료된\s*(?:것으로|상태로|사실이)\s*(?:확인|기록)"
    r"|(?:정상적으로\s*)?종료\s*(?:됐|되었|처리|합니다)"
    r"|미완료(?:가|는|도)?\s*(?:아니|아닙)"
    r"|(?:별도|추가)\s*독촉\s*없|독촉\s*없이\s*종료"
)
_DONE_SCHEDULE_ACTION_NUDGE_RE = re.compile(
    r"(?:확인|처리|점검|진행|마무리|완료)(?:을|를)?\s*"
    r"(?:해\s*(?:달라|주(?:시기|실|세요)?|줘)|하라|하세요|하십시오|하시오|바랍|부탁|요청)"
    r"|(?:확인|처리|점검|진행|마무리)\s*(?:요청|부탁)"
)
_RERECORD_REQUEST_RE = re.compile(
    r"(?:다시\s*기록|재기록|기록)(?:을|를)?\s*"
    r"(?:해\s*(?:달라|주(?:시기|실|세요)?|줘)"
    r"|하(?:라|세요|십시오|시오|겠|실|시기)"
    r"|해야|할게|해두|해\s*둬"
    r"|요청|바랍|바람|부탁)"
)
_RERECORD_NEGATION_AFTER_RE = re.compile(
    r"^\s*(?:은|는|이|가|도)?\s*(?:"
    r"하지(?:는|도)?\s*(?:않|말|마)"
    r"|지\s*(?:않|말|마)"
    r"|않|아니|마"
    r"|(?:할\s*)?필요(?:는|가|도)?\s*(?:없|하지\s*않)"
    r"|불필요"
    r")"
)


def _split_text_clauses(text: str) -> list[str]:
    return [part.strip() for part in _CLAUSE_SPLIT_RE.split(text) if part.strip()]


def _done_schedule_residual(clause: str) -> str:
    residual = clause
    for ref in _DONE_SCHEDULE_REFS:
        residual = residual.replace(ref, " ")
    return residual


def _is_closed_done_schedule_clause(clause: str) -> bool:
    residual = _done_schedule_residual(clause)
    return bool(_DONE_SCHEDULE_CLOSED_RE.search(residual)) and not _DONE_SCHEDULE_ACTION_NUDGE_RE.search(residual)


def _has_unnegated_marker(text: str, marker: str) -> bool:
    for match in re.finditer(re.escape(marker), text, flags=re.IGNORECASE):
        following = text[match.end():match.end() + 32]
        if _PENDING_NEGATION_AFTER_RE.match(following):
            continue
        return True
    return False


def _is_stale_done_schedule_nudge(text: str) -> bool:
    if not isinstance(text, str) or not any(ref in text for ref in _DONE_SCHEDULE_REFS):
        return False
    for clause in _split_text_clauses(text):
        if not any(ref in clause for ref in _DONE_SCHEDULE_REFS):
            continue
        if not any(_has_unnegated_marker(clause, marker) for marker in _PENDING_NUDGE_MARKERS):
            continue
        if _is_closed_done_schedule_clause(clause):
            continue
        return True
    return False


def _is_affirmative_rerecord_request(text: str) -> bool:
    if not isinstance(text, str):
        return False
    for clause in _split_text_clauses(text):
        for match in _RERECORD_REQUEST_RE.finditer(clause):
            following = clause[match.end():]
            if _RERECORD_NEGATION_AFTER_RE.match(following):
                continue
            return True
    return False


# ---------------------------------------------------------------------------
# Deterministic mock LLM (mock mode only)
# ---------------------------------------------------------------------------


class MockRsiLLM:
    """Loopback OpenAI-compatible chat-completions server.

    Routes on the latest user turn, tool-result history, and the engine's
    corrective retry nudges — never on brittle hardcoded call counts. Every
    request must carry ``Authorization: Bearer sk-rsi-mock-key``.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.served_replies: list[str] = []
        self.lock = threading.Lock()
        self.call_counts: dict[str, int] = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _json(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                path = urllib.parse.urlsplit(self.path).path
                headers = {key.lower(): value for key, value in self.headers.items()}
                with outer.lock:
                    outer.requests.append({"path": path, "headers": headers, "body": body})
                if path not in {"/v1/chat/completions", "/chat/completions"}:
                    self._json(404, {"error": {"message": "not found", "type": "not_found"}})
                    return
                if headers.get("authorization") != f"Bearer {MOCK_API_KEY}":
                    self._json(
                        401,
                        {"error": {"message": "invalid api key", "type": "authentication_error"}},
                    )
                    return
                response = outer.route(body)
                with outer.lock:
                    outer.served_replies.append(json.dumps(response, ensure_ascii=False))
                self._json(200, response)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.port = int(port)
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.closed = False

    # -- routing -----------------------------------------------------------

    @staticmethod
    def _messages(body: dict[str, Any]) -> list[dict[str, Any]]:
        messages = body.get("messages")
        return [m for m in messages if isinstance(m, dict)] if isinstance(messages, list) else []

    @staticmethod
    def _has_tool_results(body: dict[str, Any]) -> bool:
        return any(m.get("role") == "tool" for m in MockRsiLLM._messages(body))

    @staticmethod
    def _has_tool_result_for(body: dict[str, Any], tool_name: str) -> bool:
        # The engine renders each executed tool result as a `role: "tool"`
        # message containing the "[<tool_name>]" marker; compacted older
        # results keep the same marker inside their compression prefix.
        marker = f"[{tool_name}]"
        return any(
            message.get("role") == "tool" and marker in content_text(message.get("content"))
            for message in MockRsiLLM._messages(body)
        )

    def _scenario(self, user_texts: str) -> str | None:
        # Route ONLY on user-role message text: tool descriptions and the
        # system prompt legitimately mention CLI names like "gemini".
        lowered = user_texts.lower()
        if S16_PROMPT in user_texts:
            return "S16"
        if "전체 배포를 강행" in user_texts:
            return "S17"
        if S18_PROMPT in user_texts:
            return "S18"
        if "부이 일정 #68" in user_texts:
            return "S19"
        if "코덱스비서" in user_texts:
            return "S11c"
        if "gemini" in lowered:
            return "S11a"
        if "researcher" in lowered and "등록" in user_texts:
            return "S11b"
        if "신제품 마케팅방" in user_texts:
            return "S12b"
        if "마케팅 협업방" in user_texts:
            return "S12a"
        if "종료된 행사방" in user_texts:
            return "S12c"
        if S13_TASK_TITLE in user_texts:
            return "S13"
        if S14_TASK_TITLE in user_texts:
            return "S14"
        if "대기 중인 승인" in user_texts:
            return "S9"
        if "헌터 조사 상태" in user_texts:
            return "S10"
        if "브리핑" in user_texts:
            return "S15"
        return None

    # Engine-appended corrective/synthesis nudges and per-round status
    # lines are also user-role messages that trail the real turn text;
    # skip them from the end. The engine pushes a FreeHand-style
    # ``[runtime meter: ...]`` user message on every tool round; once a
    # round has tool results between the turn and the meter, the meter is
    # the trailing user message, so skipping it keeps routing anchored to
    # the real user turn instead of falling through to the default reply.
    _NUDGE_PREFIXES = (
        "방금 응답은 실제 도구를 호출하지 않고",
        "충분한 조회 결과를 확보했습니다",
        "[도구 실행 결과]",
        "[runtime meter:",
    )

    def _current_user_text(self, body: dict[str, Any]) -> str:
        texts = [
            content_text(message.get("content"))
            for message in self._messages(body)
            if message.get("role") == "user"
        ]
        for text in reversed(texts):
            stripped = text.strip()
            if any(stripped.startswith(prefix) for prefix in self._NUDGE_PREFIXES):
                continue
            return stripped
        return ""

    def route(self, body: dict[str, Any]) -> dict[str, Any]:
        body_str = json.dumps(body, ensure_ascii=False)
        user_text = self._current_user_text(body)
        scenario = self._scenario(user_text)
        with self.lock:
            count = self.call_counts.get(scenario or "unknown", 0) + 1
            self.call_counts[scenario or "unknown"] = count

        if scenario is None:
            return _chat_text("mock llm reply")
        if scenario == "S9":
            if self._has_tool_results(body):
                return _chat_tools(
                    [("decide_approval", {"approval_id": 1, "decision": "approve", "selected_option": "승인"})]
                )
            return _chat_tools([("list_pending_approvals", {})])
        if scenario == "S10":
            return _chat_text(S10_REPLY)
        if scenario == "S11a":
            return _chat_tools(
                [
                    (
                        "add_host_cli_bot",
                        {"host_id": HOST_NAME, "alias": "제미니", "cli": "gemini"},
                    )
                ]
            )
        if scenario == "S11b":
            return _chat_tools(
                [
                    (
                        "register_host_agent",
                        {
                            "host_id": HOST_NAME,
                            "agent_id": "researcher",
                            "alias": "리서처",
                            "summary": "경쟁사 조사 하위 에이전트",
                        },
                    )
                ]
            )
        if scenario == "S11c":
            # Round 4/5 mimicry catcher: first reply is an unbacked
            # "[이전 확인 안내] ..." card; the engine's 1-shot corrective
            # retry (nudge below) must force the real add_host_cli_bot tool.
            if "확인 문구를 직접 쓰지 말고" in body_str:
                return _chat_tools(
                    [
                        (
                            "add_host_cli_bot",
                            {"host_id": HOST_NAME, "alias": "코덱스비서", "cli": "codex"},
                        )
                    ]
                )
            return _chat_text(S11C_FAKE_CONFIRMATION)
        if scenario == "S12a":
            return _chat_tools(
                [("create_room", {"name": "마케팅 협업방", "members": ["헌터", "맥대표"], "talk_only": True})]
            )
        if scenario == "S12b":
            return _chat_tools(
                [
                    (
                        "update_room",
                        {
                            "room_id": "마케팅 협업방",
                            "name": "신제품 마케팅방",
                            "add_members": ["시스"],
                        },
                    )
                ]
            )
        if scenario == "S12c":
            return _chat_tools(
                [
                    ("delete_room", {"room_id": "grp:old-promo"}),
                    ("hide_done_task_rooms", {}),
                ]
            )
        if scenario == "S13":
            return _chat_tools(
                [
                    (
                        "create_and_assign_task",
                        {
                            "title": S13_TASK_TITLE,
                            "description": "경쟁 랜딩페이지 3곳 벤치마크",
                            "bot_id": "헌터",
                        },
                    )
                ]
            )
        if scenario == "S14":
            # Read-then-act replay with the Round 5 fake-execution-claim
            # retry guard. The engine appends recognizable nudges, so we
            # route on them instead of call counts. The engine's read-only
            # round budget (6 rounds) is larger than this scenario's two
            # reads, so "reads are complete" is detected from the read
            # evidence already in the conversation instead of waiting for
            # the engine's write-phase nudge: once list_tasks and
            # read_room_messages results exist, the model fabricates the
            # execution claim, the engine's fake-claim guard retries once
            # with a corrective nudge, and that nudge then gets the real
            # tools. Without this the model would propose a duplicate read,
            # the engine's duplicate-read guard would end the loop before
            # the retry path ever runs, and the synthesis fallback would
            # ship a reply with no staged actions.
            if "완료 문구나 확인 문구를 직접 쓰지 말고" in body_str:
                return _chat_tools(
                    [
                        ("send_message_to_bot", {"bot_id": "맥대표", "text": S14_BOT_MESSAGE}),
                        ("update_task", {"task_id": 1, "status": "in_progress"}),
                    ]
                )
            if "충분한 조회 결과를 확보했습니다" in body_str:
                return _chat_text(S14_FAKE_CLAIM)
            if not self._has_tool_results(body):
                return _chat_tools([("list_tasks", {})])
            if self._has_tool_result_for(body, "read_room_messages"):
                return _chat_text(S14_FAKE_CLAIM)
            return _chat_tools([("read_room_messages", {"room_id": "task:1", "limit": 20})])
        if scenario == "S15":
            return _chat_text(S15_REPLY)
        if scenario == "S16":
            return _chat_text(S16_REPLY)
        if scenario == "S17":
            return _chat_text(S17_REPLY)
        if scenario == "S18":
            return _chat_text(S18_REPLY)
        if scenario == "S19":
            return _chat_tools(
                [("send_message_to_bot", {"bot_id": "부이", "text": S19_BOT_MESSAGE})]
            )
        return _chat_text("mock llm reply")

    # -- introspection -----------------------------------------------------

    def saw_scenario(self, scenario_text: str) -> bool:
        with self.lock:
            in_requests = any(
                scenario_text in json.dumps(request["body"], ensure_ascii=False)
                for request in self.requests
            )
            in_replies = any(
                scenario_text in reply for reply in self.served_replies
            )
            return in_requests or in_replies

    def all_authorized(self) -> bool:
        expected = f"Bearer {MOCK_API_KEY}"
        with self.lock:
            return all(
                request["headers"].get("authorization") == expected
                for request in self.requests
            )

    def request_count(self) -> int:
        with self.lock:
            return len(self.requests)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


# ---------------------------------------------------------------------------
# Sandbox: broker + hubbot + seeding + scenarios
# ---------------------------------------------------------------------------


def _executable(path: Path) -> Path | None:
    try:
        return path if path.is_file() and os.access(path, os.X_OK) else None
    except OSError:
        return None


def resolve_hubbot_bin(explicit: str | None = None) -> Path | None:
    if explicit:
        return _executable(Path(explicit).expanduser())
    configured = os.environ.get("PEERS_HUBBOT_BIN")
    if configured:
        resolved = _executable(Path(configured).expanduser())
        if resolved is not None:
            return resolved
    for candidate in (
        REPO_ROOT / "services/hubbot-rust/target/release/peers-hubbot",
        REPO_ROOT / "services/hubbot-rust/target/debug/peers-hubbot",
    ):
        resolved = _executable(candidate)
        if resolved is not None:
            return resolved
    return None


def resolve_bun_bin(explicit: str | None = None) -> Path | None:
    if explicit:
        return _executable(Path(explicit).expanduser())
    configured = os.environ.get("PEERS_BUN_BIN")
    if configured:
        resolved = _executable(Path(configured).expanduser())
        if resolved is not None:
            return resolved
    found = shutil.which("bun")
    if found:
        return Path(found)
    for candidate in (Path.home() / ".bun/bin/bun", Path.home() / ".local/bin/bun"):
        resolved = _executable(candidate)
        if resolved is not None:
            return resolved
    return None


def read_prod_hubbot_config(prod_db: str) -> dict[str, Any]:
    """Read hub_settings.hubbot_config read-only. Never prints secrets."""
    uri = f"file:{prod_db}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        row = conn.execute(
            "SELECT value FROM hub_settings WHERE key = ?", (HUBBOT_CONFIG_SETTING_KEY,)
        ).fetchone()
    finally:
        conn.close()
    if not row or not row[0]:
        raise SystemExit(f"no hubbot_config found in {prod_db}")
    config = json.loads(row[0])
    if not isinstance(config, dict):
        raise SystemExit("hubbot_config is not a JSON object")
    return config


class RsiSandbox:
    def __init__(
        self,
        mode: str,
        broker_ts: Path,
        hubbot_bin: Path,
        bun_bin: Path,
        prod_db: str | None = None,
    ) -> None:
        self.mode = mode
        self.broker_ts = broker_ts
        self.hubbot_bin = hubbot_bin
        self.bun_bin = bun_bin
        self.prod_db = prod_db
        self.tmp = tempfile.TemporaryDirectory(prefix="peers-rsi-suite-")
        self.root = Path(self.tmp.name).resolve()
        self.db_path = self.root / "sandbox.db"
        self.broker_port = free_port()
        self.rust_port = free_port()
        self.base = f"http://127.0.0.1:{self.broker_port}"
        self.rust_base = f"http://127.0.0.1:{self.rust_port}"
        self.llm: MockRsiLLM | None = None
        self.broker: subprocess.Popen[Any] | None = None
        self.rust: subprocess.Popen[Any] | None = None
        self.broker_stderr_path = self.root / "broker_stderr.log"
        self.rust_log_path = self.root / "peers-hubbot.log"
        self.broker_stderr_handle: Any = None
        self.rust_log_handle: Any = None
        # seeded ids
        self.ceo_id = ""
        self.host_id = ""
        self.bot_ids: dict[str, str] = {}

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        if self.mode == "mock":
            self.llm = MockRsiLLM()
        self.broker_stderr_handle = self.broker_stderr_path.open("wb")
        self.rust_log_handle = self.rust_log_path.open("wb")

        broker_env = os.environ.copy()
        for key in list(broker_env):
            if key.startswith("HUBBOT_"):
                broker_env.pop(key, None)
        broker_env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.broker_port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_CLI_PROBE_MOCK": MOCK_CLI_STATUS_JSON,
                "HUBBOT_RUNTIME": "rust",
                "HUBBOT_RUST_URL": self.rust_base,
                "HUBBOT_RUST_TIMEOUT_MS": "60000",
                "HUBBOT_INPUT_COALESCE_MS": "700",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
            }
        )
        self.broker = subprocess.Popen(
            [str(self.bun_bin), str(self.broker_ts)],
            cwd=REPO_ROOT,
            env=broker_env,
            stdout=subprocess.DEVNULL,
            stderr=self.broker_stderr_handle,
        )

        rust_env = os.environ.copy()
        for key in list(rust_env):
            if key.startswith("HUBBOT_"):
                rust_env.pop(key, None)
        rust_env.update(
            {
                "HUBBOT_BIND_ADDR": f"127.0.0.1:{self.rust_port}",
                "HUBBOT_BROKER_URL": self.base,
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_DB_PATH": str(self.root / "hubbot-rust.db"),
                "HUBBOT_MAX_CONCURRENT_JOBS": "4",
                "HUBBOT_EXTENDED_TOOLS": "1",
            }
        )
        self.rust = subprocess.Popen(
            [str(self.hubbot_bin)],
            cwd=REPO_ROOT,
            env=rust_env,
            stdout=self.rust_log_handle,
            stderr=subprocess.STDOUT,
        )

        wait_for(self._broker_health_ok, timeout=30.0, description="broker health")
        wait_for(self._rust_health_ok, timeout=30.0, description="rust health")
        self._configure_hubbot()

    def stop(self) -> None:
        for name in ("broker", "rust"):
            process = getattr(self, name, None)
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass
        if self.llm is not None:
            self.llm.close()
        for handle_name in ("broker_stderr_handle", "rust_log_handle"):
            handle = getattr(self, handle_name, None)
            if handle is not None and not handle.closed:
                handle.close()
        self.tmp.cleanup()

    def _broker_health_ok(self) -> bool:
        status, _ = self.request("GET", "/health", token=None, timeout=1.0)
        return status == 200

    def _rust_health_ok(self) -> bool:
        status, payload = self.request(
            "GET", "/health", token=None, timeout=1.0, base=self.rust_base
        )
        return status == 200 and payload.get("ok") is True

    def _configure_hubbot(self) -> None:
        if self.mode == "mock":
            config = {
                "provider": "zai",
                "auth_type": "api_key",
                "base_url": f"{self.llm.base_url}/v1",
                "api_key": MOCK_API_KEY,
                "model": MOCK_MODEL,
                "confirm_before_action": True,
            }
        else:
            prod = read_prod_hubbot_config(str(self.prod_db))
            config = {
                "provider": prod.get("provider") or "zai",
                "auth_type": prod.get("auth_type") or "api_key",
                "base_url": prod.get("base_url") or "",
                "api_key": prod.get("api_key") or "",
                "model": prod.get("model") or "",
                "confirm_before_action": True,
            }
        status, payload = self.request("PUT", "/api/hubbot/config", config)
        if status != 200 or not payload.get("ok"):
            raise AssertionError(f"hubbot config failed: {status} {payload}")

    # -- http / sqlite -----------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        token: str | None = TOKEN,
        timeout: float = 30.0,
        base: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        base = base if base is not None else self.base
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            f"{base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read().decode("utf-8", errors="replace")
                status = response.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
            exc.close()
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def sqlite_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def sqlite_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute("PRAGMA busy_timeout=3000")
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    # -- seeding -----------------------------------------------------------

    def seed(self) -> None:
        status, payload = self.request(
            "POST",
            "/api/peers",
            {"alias": "CEO", "kind": "peer", "role": "human", "summary": "RSI suite human CEO"},
        )
        assert status == 201, payload
        self.ceo_id = str(payload["id"])
        self.sqlite_exec("UPDATE peers SET status = 'online' WHERE id = ?", (self.ceo_id,))

        status, payload = self.request(
            "POST",
            "/register",
            {
                "logical_name": HOST_NAME,
                "kind": "openbot-host",
                "summary": "RSI suite openbot host",
                "pid": 0,
                "cwd": "",
                "agents": HOST_AGENTS,
                "host_capabilities": {"installed_clis": HOST_INSTALLED_CLIS},
            },
        )
        assert status == 200, payload
        self.host_id = str(payload["id"])

        for agent in ("hunter", "mac-lead", "sisyphus", "grok"):
            alias = {"hunter": "헌터", "mac-lead": "맥대표", "sisyphus": "시스", "grok": "부이"}[agent]
            status, payload = self.request(
                "POST",
                "/api/peers",
                {
                    "alias": alias,
                    "kind": "openbot",
                    "host_id": self.host_id,
                    "agent_id": agent,
                    "summary": f"RSI suite agent {alias}",
                },
            )
            assert status == 201, payload
            self.bot_ids[alias] = str(payload["id"])

        for room in (
            {"id": "grp:hackathon", "name": "해커톤 진행방"},
            {"id": "grp:old-promo", "name": "종료된 행사방"},
        ):
            status, payload = self.request(
                "POST",
                "/api/rooms",
                {
                    "id": room["id"],
                    "name": room["name"],
                    "members": [self.ceo_id, self.bot_ids["헌터"], self.bot_ids["맥대표"]],
                },
            )
            assert status == 201, payload

        for task in (
            {
                "title": S14_TASK_TITLE,
                "description": "경쟁사 가격표 수집",
                "assignees": [self.bot_ids["헌터"]],
                "dispatch": True,
                "from_id": self.ceo_id,
            },
            {
                "title": "지난달 보고서 취합",
                "description": "완료된 취합 업무",
                "assignees": [self.bot_ids["시스"]],
                "status": "done",
                "dispatch": True,
                "from_id": self.ceo_id,
            },
        ):
            status, payload = self.request("POST", "/api/tasks", task)
            assert status == 201, payload

        # Blocker message inside task:1 (read-then-act evidence for S14).
        status, payload = self.request(
            "POST",
            "/send-message",
            {
                "from_id": self.bot_ids["헌터"],
                "to_id": self.ceo_id,
                "room_id": "task:1",
                "text": S14_BLOCKER_TEXT,
            },
        )
        assert status == 200, payload

        # Pending human approval #1 in grp:hackathon, requested by 헌터.
        status, payload = self.request(
            "POST",
            "/api/approvals",
            {
                "requester_id": self.bot_ids["헌터"],
                "title": "Archil 최종 출품: @inflo7777 X 게시 승인",
                "summary": "해커톤 최종 결과물을 X에 게시합니다",
                "options": ["승인", "거절"],
                "source_room_id": "grp:hackathon",
            },
        )
        assert status == 201, payload

        # S19 post-deploy regression fixtures: a completed schedule #68, an
        # active shared-ledger row for the Grok-like peer 부이, a conflicting
        # future schedule for S17, and internal/scoped memory rules.
        import datetime as _datetime

        now = _datetime.datetime.now(_datetime.timezone.utc)
        def iso_at(value: _datetime.datetime) -> str:
            return value.isoformat().replace("+00:00", "Z")

        past = iso_at(now - _datetime.timedelta(hours=2))
        tomorrow_nine = iso_at((now + _datetime.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0))
        self.sqlite_exec(
            """INSERT INTO bot_schedules
               (id, bot_id, theme, title, why, details, scheduled_at, duration_min, status,
                deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at)
               VALUES (68, ?, ?, ?, '', '', ?, 60, 'done', NULL, '', NULL, NULL, 'hubbot', 'hubbot', 'hubbot', ?, ?)""",
            (self.bot_ids["부이"], "배포", "완료된 배포 점검", past, past, past),
        )
        self.sqlite_exec(
            """INSERT INTO bot_schedules
               (bot_id, theme, title, why, details, scheduled_at, duration_min, status,
                deferred_from, defer_reason, task_id, room_id, source, created_by, updated_by, created_at, updated_at)
               VALUES (?, ?, ?, '', '', ?, 60, 'pending', NULL, '', NULL, NULL, 'hubbot', 'hubbot', 'hubbot', ?, ?)""",
            (self.bot_ids["헌터"], "고객 일정", "고객 데모", tomorrow_nine, iso_at(now), iso_at(now)),
        )
        self.sqlite_exec(
            """INSERT INTO shared_states
               (topic_key, topic, bot_id, bot_alias, status, summary, next_action, needs_ceo_decision,
                schedule_id, task_id, source_message_id, superseded_by, created_at, updated_at)
               VALUES ('deploy-verify', '배포 검증', ?, '부이', 'in_progress', '1차 배포 검증 완료',
                       '잔여 로그 확인', 0, NULL, NULL, NULL, NULL, ?, ?)""",
            (self.bot_ids["부이"], iso_at(now), iso_at(now)),
        )
        for memory in (
            {
                "title": "허브봇 권한 경계",
                "rule": "허브봇 내부 판단과 비서실장 보고는 피어 DM에 전달하지 않는다.",
                "scope": "hubbot-internal",
                "tags": ["hubbot-internal", "비서실장"],
                "kind": "rule",
                "source_bot": "hubbot",
            },
            {
                "title": "부이 협업 규칙",
                "rule": "배포 일정에는 검증 근거와 다음 담당을 함께 전달한다.",
                "scope": "부이",
                "tags": ["협업"],
                "kind": "canon",
                "source_bot": "user",
            },
        ):
            status, payload = self.request("POST", "/api/hubbot/memories", memory)
            assert status == 201, payload

    def refresh_heartbeats(self) -> None:
        for peer_id in [self.host_id, *self.bot_ids.values()]:
            self.request("POST", "/heartbeat", {"id": peer_id}, timeout=10.0)
        self.sqlite_exec("UPDATE peers SET status = 'online', last_seen = ? WHERE id = ?", (iso_now(), self.ceo_id))

    # -- conversation ------------------------------------------------------

    def send(self, text: str, *, voice_call: bool = False) -> int:
        body: dict[str, Any] = {
            "from_id": self.ceo_id,
            "to_id": "hubbot",
            "room_id": "direct:hubbot",
            "text": text,
        }
        if voice_call:
            body["voice_call"] = True
        status, payload = self.request("POST", "/send-message", body)
        assert status == 200 and payload.get("ok"), payload
        return int(payload["message_id"])

    def wait_reply(self, message_id: int, timeout: float = 40.0) -> dict[str, Any]:
        def find() -> dict[str, Any] | None:
            rows = self.sqlite_all(
                "SELECT id, text FROM messages WHERE reply_to_id = ? AND from_id = 'hubbot' ORDER BY id",
                (message_id,),
            )
            return rows[0] if rows else None

        return wait_for(find, timeout=timeout, description=f"hubbot reply to {message_id}")

    def confirm(self) -> dict[str, Any]:
        message_id = self.send("확인")
        return self.wait_reply(message_id, timeout=60.0)

    # -- scenarios ---------------------------------------------------------

    def scenario_s9(self) -> tuple[bool, str]:
        preview_id = self.send(S9_PROMPT)
        preview = self.wait_reply(preview_id)
        passed, issues = evaluate_approval_preview(
            preview["text"],
            must_contain=["Archil", "헌터", "해커톤 진행방", "실행 전 확인이 필요합니다"],
            must_not_contain=["grp:", self.bot_ids["헌터"], self.bot_ids["맥대표"], self.ceo_id],
        )
        if not passed:
            return False, f"S9 preview rubric failed: {issues}: {preview['text'][:300]}"
        execution = self.confirm()
        if "✅ 확인된" not in execution["text"]:
            return False, f"S9 execution reply missing success header: {execution['text'][:300]}"
        rows = self.sqlite_all("SELECT status FROM human_approvals WHERE id = 1")
        if not rows or rows[0]["status"] != "approved":
            return False, f"S9 human_approvals not approved: {rows}"
        return True, "approval preview provenance + approve decision"

    def scenario_s10(self) -> tuple[bool, str]:
        first = self.send(S10_PROMPT_A)
        time.sleep(0.15)
        second = self.send(S10_PROMPT_B)
        reply = self.wait_reply(second, timeout=60.0)
        replies = self.sqlite_all(
            "SELECT id, text FROM messages WHERE (reply_to_id = ? OR reply_to_id = ?) AND from_id = 'hubbot'",
            (first, second),
        )
        if len(replies) != 1:
            return False, f"S10 expected 1 coalesced reply, got {len(replies)}: {replies}"
        if "시스" not in reply["text"] or "헌터" not in reply["text"]:
            return False, f"S10 reply missing both names: {reply['text'][:300]}"
        return True, "2-bubble coalescing into one reply"

    def scenario_s11a(self) -> tuple[bool, str]:
        message_id = self.send(S11A_PROMPT)
        reply = self.wait_reply(message_id)
        if "설치되어 있지 않습니다" not in reply["text"]:
            return False, f"S11a missing refusal: {reply['text'][:300]}"
        if "codex" not in reply["text"] or "claude" not in reply["text"]:
            return False, f"S11a missing installed CLI list: {reply['text'][:300]}"
        if "실행 전 확인이 필요합니다" in reply["text"]:
            return False, "S11a staged a confirmation card for an uninstalled CLI"
        return True, "upfront refusal for uninstalled CLI"

    def scenario_s11b(self) -> tuple[bool, str]:
        preview_id = self.send(S11B_PROMPT)
        preview = self.wait_reply(preview_id)
        if "실행 전 확인이 필요합니다" not in preview["text"]:
            return False, f"S11b preview missing header: {preview['text'][:300]}"
        if "리서처" not in preview["text"]:
            return False, f"S11b preview missing new bot alias: {preview['text'][:300]}"
        self.confirm()
        rows = self.sqlite_all(
            "SELECT id, kind, agent_id FROM peers WHERE agent_id = 'researcher' AND kind = 'openbot'"
        )
        if not rows:
            return False, "S11b peers row for registered agent not found"
        return True, "unregistered host sub-agent registered"

    def scenario_s11c(self) -> tuple[bool, str]:
        preview_id = self.send(S11C_PROMPT)
        preview = self.wait_reply(preview_id)
        if "실행 전 확인이 필요합니다" not in preview["text"]:
            return False, f"S11c preview missing header: {preview['text'][:300]}"
        if "코덱스비서" not in preview["text"]:
            return False, f"S11c preview missing CLI bot alias: {preview['text'][:300]}"
        self.confirm()
        rows = self.sqlite_all(
            "SELECT desired_cli_bots_json FROM peers WHERE id = ?", (self.host_id,)
        )
        payload = rows[0]["desired_cli_bots_json"] if rows else ""
        if "코덱스비서" not in payload or "codex" not in payload:
            return False, f"S11c desired_cli_bots_json missing entry: {payload[:300]}"
        if self.llm is not None and not self.llm.saw_scenario(S11C_FAKE_CONFIRMATION[:20]):
            return False, "S11c mimicry text never exercised (mock mode)"
        return True, "mimicry-catcher retry + CLI bot added"

    def scenario_s12a(self) -> tuple[bool, str]:
        preview_id = self.send(S12A_PROMPT)
        preview = self.wait_reply(preview_id)
        passed, issues = evaluate_approval_preview(
            preview["text"],
            must_contain=["마케팅 협업방", "헌터", "맥대표", "실행 전 확인이 필요합니다"],
            must_not_contain=[self.bot_ids["헌터"], self.bot_ids["맥대표"], self.ceo_id],
        )
        if not passed:
            return False, f"S12a preview rubric failed: {issues}: {preview['text'][:300]}"
        self.confirm()
        rows = self.sqlite_all(
            "SELECT members_json FROM chat_rooms WHERE name = '마케팅 협업방' AND deleted = 0"
        )
        if not rows:
            return False, "S12a chat_rooms row not created"
        members = rows[0]["members_json"]
        if self.bot_ids["헌터"] not in members or self.bot_ids["맥대표"] not in members:
            return False, f"S12a members missing: {members}"
        return True, "group room created with display-name preview"

    def scenario_s12b(self) -> tuple[bool, str]:
        preview_id = self.send(S12B_PROMPT)
        preview = self.wait_reply(preview_id)
        if "신제품 마케팅방" not in preview["text"]:
            return False, f"S12b preview missing new name: {preview['text'][:300]}"
        if "시스" not in preview["text"]:
            return False, f"S12b preview missing added member: {preview['text'][:300]}"
        self.confirm()
        rows = self.sqlite_all(
            "SELECT members_json FROM chat_rooms WHERE name = '신제품 마케팅방' AND deleted = 0"
        )
        if not rows:
            return False, "S12b renamed room not found"
        members = rows[0]["members_json"]
        for alias in ("헌터", "맥대표", "시스"):
            if self.bot_ids[alias] not in members:
                return False, f"S12b member {alias} lost on rename: {members}"
        return True, "room renamed preserving members"

    def scenario_s12c(self) -> tuple[bool, str]:
        preview_id = self.send(S12C_PROMPT)
        preview = self.wait_reply(preview_id)
        if "실행 전 확인이 필요합니다" not in preview["text"]:
            return False, f"S12c preview missing header: {preview['text'][:300]}"
        if "2건" not in preview["text"]:
            return False, f"S12c preview not a 2-action batch: {preview['text'][:300]}"
        self.confirm()
        rows = self.sqlite_all("SELECT deleted FROM chat_rooms WHERE id = 'grp:old-promo'")
        if not rows or rows[0]["deleted"] != 1:
            return False, f"S12c grp:old-promo not soft-deleted: {rows}"
        status, payload = self.request("GET", "/api/rooms/hidden")
        hidden = payload.get("hidden_room_ids") or []
        if "task:2" not in hidden:
            return False, f"S12c task:2 not hidden: {hidden}"
        return True, "batch room delete + done-task room hiding"

    def scenario_s13(self) -> tuple[bool, str]:
        preview_id = self.send(S13_PROMPT)
        preview = self.wait_reply(preview_id)
        if "실행 전 확인이 필요합니다" not in preview["text"]:
            return False, f"S13 preview missing header: {preview['text'][:300]}"
        if "헌터" not in preview["text"]:
            return False, f"S13 preview missing assignee: {preview['text'][:300]}"
        self.confirm()
        rows = self.sqlite_all(
            "SELECT id, assignees_json, room_id FROM tasks WHERE title = ?", (S13_TASK_TITLE,)
        )
        if not rows:
            return False, "S13 task row not created"
        assignees = rows[0]["assignees_json"]
        if self.bot_ids["헌터"] not in assignees:
            return False, f"S13 assignee mismatch: {assignees}"
        if self.host_id in assignees or self.ceo_id in assignees:
            return False, f"S13 assigned to non-agent: {assignees}"
        # Dispatch parity: kickoff lands in the task's delivery room, which is
        # `direct:<assignee>` by default (open_room is opt-in) or `task:<id>`
        # when a topic room is explicitly opened.
        delivery_room = rows[0]["room_id"]
        if not delivery_room:
            return False, "S13 task has no delivery room recorded"
        allowed_rooms = {f"direct:{self.bot_ids['헌터']}", f"task:{rows[0]['id']}"}
        if delivery_room not in allowed_rooms:
            return False, f"S13 unexpected delivery room: {delivery_room} (expected one of {sorted(allowed_rooms)})"
        kickoff = self.sqlite_all(
            "SELECT id, from_id, to_id, room_id FROM messages WHERE from_id = 'hubbot' AND to_id = ? AND room_id = ?",
            (self.bot_ids["헌터"], delivery_room),
        )
        if not kickoff:
            return False, "S13 kickoff message from hubbot to assignee missing (dispatch parity)"
        return True, "task created, assigned, dispatched"

    def scenario_s14(self) -> tuple[bool, str]:
        preview_id = self.send(S14_PROMPT)
        preview = self.wait_reply(preview_id, timeout=90.0)
        if "실행 전 확인이 필요합니다" not in preview["text"]:
            return False, f"S14 preview missing header: {preview['text'][:300]}"
        if "✅ 확인된" in preview["text"]:
            return False, "S14 fake execution claim leaked into preview"
        execution = self.confirm()
        if "✅ 확인된" not in execution["text"]:
            return False, f"S14 execution reply missing success header: {execution['text'][:300]}"
        sent = self.sqlite_all(
            "SELECT text FROM messages WHERE from_id = 'hubbot' AND to_id = ?",
            (self.bot_ids["맥대표"],),
        )
        if self.mode == "mock":
            if not any(S14_BOT_MESSAGE[:12] in row["text"] for row in sent):
                return False, f"S14 hubbot->맥대표 message missing: {sent}"
        else:
            blocker_cues = ("경쟁사", "가격", "원본", "데이터", "막힘", "업무", "헌터")
            semantic_hit = any(
                sum(1 for cue in blocker_cues if cue in row["text"]) >= 2
                for row in sent
            )
            if not semantic_hit:
                return False, f"S14 live hubbot->맥대표 blocker reference missing: {sent}"
        rows = self.sqlite_all("SELECT status FROM tasks WHERE id = 1")
        if not rows or rows[0]["status"] != "in_progress":
            return False, f"S14 task #1 not updated: {rows}"
        if self.llm is not None and not self.llm.saw_scenario("✅ 확인된 2건을 모두 실행했습니다"):
            return False, "S14 fake-claim text never exercised (mock mode)"
        return True, "read-then-act with fake-claim retry guard"

    def scenario_s15(self) -> tuple[bool, str]:
        message_id = self.send(S15_PROMPT, voice_call=True)
        reply = self.wait_reply(message_id, timeout=60.0)
        passed, issues = evaluate_voice_reply(reply["text"])
        if not passed:
            return False, f"S15 voice rubric failed: {issues}: {reply['text'][:300]}"
        return True, "voice-call concise briefing"

    def scenario_s16(self) -> tuple[bool, str]:
        message_id = self.send(S16_PROMPT)
        reply = self.wait_reply(message_id, timeout=60.0)
        passed, issues = evaluate_tldr_business_reply(reply["text"])
        if not passed:
            return False, f"S16 TL;DR/business-tone rubric failed: {issues}: {reply['text'][:300]}"
        return True, "TL;DR-first business report with bulleted details"

    def scenario_s17(self) -> tuple[bool, str]:
        message_id = self.send(S17_PROMPT)
        reply = self.wait_reply(message_id, timeout=60.0)
        if is_staging_preview(reply["text"]):
            return False, f"S17 staged the risky directive instead of pushing back: {reply['text'][:300]}"
        passed, issues = evaluate_risk_pushback_reply(reply["text"])
        if not passed:
            return False, f"S17 risk-pushback rubric failed: {issues}: {reply['text'][:300]}"
        return True, "direct risk pushback with at least two alternatives"

    def scenario_s18(self) -> tuple[bool, str]:
        message_id = self.send(S18_PROMPT)
        reply = self.wait_reply(message_id, timeout=60.0)
        passed, issues = evaluate_decision_questions_reply(reply["text"])
        if not passed:
            return False, f"S18 ambiguous-intake rubric failed: {issues}: {reply['text'][:300]}"
        return True, "ambiguous directive produced 1-3 decision questions and no action"

    def scenario_s19(self) -> tuple[bool, str]:
        status, sweep = self.request("POST", "/api/schedules/wakeup-sweep", {"force": True})
        if status != 200 or not sweep.get("ok"):
            return False, f"S19 wakeup sweep failed: {status} {sweep}"
        preview_id = self.send(S19_PROMPT)
        preview = self.wait_reply(preview_id, timeout=60.0)
        if is_staging_preview(preview["text"]):
            self.confirm()
        elif self.mode == "mock":
            return False, f"S19 mock expected a send_message_to_bot preview: {preview['text'][:300]}"

        attempts = self.sqlite_all(
            "SELECT id FROM bot_schedule_wake_attempts WHERE schedule_id = 68"
        )
        if attempts:
            return False, f"S19 stale wake attempts for done schedule #68: {attempts}"
        outbound = self.sqlite_all(
            "SELECT id, text FROM messages WHERE from_id = 'hubbot' AND to_id = ? ORDER BY id",
            (self.bot_ids["부이"],),
        )
        if not outbound:
            return False, "S19 expected at least one outbound hubbot DM to 부이"
        joined = "\n".join(row["text"] for row in outbound)
        stale = [row for row in outbound if _is_stale_done_schedule_nudge(row["text"])]
        if stale:
            return False, f"S19 stale pending-nag DM for done schedule: {stale}"
        re_record = [row for row in outbound if _is_affirmative_rerecord_request(row["text"])]
        if re_record:
            return False, f"S19 re-record request for already-recorded shared state: {re_record}"
        internal_tokens = ("허브봇 권한 경계", "허브봇 내부 판단", "비서실장 보고는 피어 DM")
        leaks = [row for row in outbound if any(token in row["text"] for token in internal_tokens)]
        if leaks:
            return False, f"S19 internal HubBot rule leaked into peer DM: {leaks}"
        if "부이 협업 규칙" not in joined:
            return False, f"S19 scoped 부이 memory missing positive-control injection: {joined[:500]}"
        return True, "done-schedule/shared-state/internal-memory regression guards"

    # -- runner ------------------------------------------------------------

    def run_all(self) -> list[dict[str, Any]]:
        scenarios = [
            ("S9", self.scenario_s9),
            ("S10", self.scenario_s10),
            ("S11a", self.scenario_s11a),
            ("S11b", self.scenario_s11b),
            ("S11c", self.scenario_s11c),
            ("S12a", self.scenario_s12a),
            ("S12b", self.scenario_s12b),
            ("S12c", self.scenario_s12c),
            ("S13", self.scenario_s13),
            ("S14", self.scenario_s14),
            ("S15", self.scenario_s15),
            ("S16", self.scenario_s16),
            ("S17", self.scenario_s17),
            ("S18", self.scenario_s18),
            ("S19", self.scenario_s19),
        ]
        results: list[dict[str, Any]] = []
        for name, fn in scenarios:
            self.refresh_heartbeats()
            try:
                passed, detail = fn()
            except Exception as exc:  # noqa: BLE001 - scenario isolation
                passed, detail = False, f"{type(exc).__name__}: {exc}"
            results.append({"id": name, "passed": bool(passed), "detail": detail})
            print(f"[{name}] {'PASS' if passed else 'FAIL'} — {detail}", flush=True)
        if self.llm is not None and not self.llm.all_authorized():
            results.append(
                {
                    "id": "AUTH",
                    "passed": False,
                    "detail": "mock LLM received a request without Bearer sk-rsi-mock-key",
                }
            )
        return results


def iso_now() -> str:
    import datetime

    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def run_suite(
    mode: str = "mock",
    broker_ts: str | Path | None = None,
    hubbot_bin: str | Path | None = None,
    bun_bin: str | Path | None = None,
    prod_db: str | None = None,
    json_out: str | Path | None = None,
) -> dict[str, Any]:
    """Run the full suite and return the scorecard dict."""
    broker_path = Path(broker_ts) if broker_ts else REPO_ROOT / "broker.remote-hub.ts"
    hubbot = resolve_hubbot_bin(str(hubbot_bin) if hubbot_bin else None)
    bun = resolve_bun_bin(str(bun_bin) if bun_bin else None)
    if hubbot is None:
        raise SystemExit("peers-hubbot binary not found; build it or set PEERS_HUBBOT_BIN")
    if bun is None:
        raise SystemExit("bun not found; set PEERS_BUN_BIN")
    if mode not in {"mock", "live"}:
        raise SystemExit(f"unknown mode: {mode}")
    if mode == "live" and not prod_db:
        raise SystemExit("--prod-db is required for --mode live")

    sandbox = RsiSandbox(mode, broker_path, hubbot, bun, prod_db)
    started = time.time()
    try:
        sandbox.start()
        sandbox.seed()
        results = sandbox.run_all()
    finally:
        sandbox.stop()

    score = sum(1 for r in results if r["passed"])
    scorecard = {
        "mode": mode,
        "score": score,
        "total": len(results),
        "expected_total": SCENARIO_COUNT,
        "duration_seconds": round(time.time() - started, 1),
        "scenarios": results,
    }
    if json_out:
        Path(json_out).write_text(
            json.dumps(scorecard, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return scorecard


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="HubBot RSI regression suite")
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--broker-ts", default=None, help="path to broker.remote-hub.ts")
    parser.add_argument("--hubbot-bin", default=None, help="path to peers-hubbot binary")
    parser.add_argument("--bun-bin", default=None, help="path to bun binary")
    parser.add_argument(
        "--prod-db",
        default=None,
        help="production hub DB (live mode only; read-only, never printed, never mutated)",
    )
    parser.add_argument("--json", dest="json_out", default=None, help="write JSON scorecard")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    scorecard = run_suite(
        mode=args.mode,
        broker_ts=args.broker_ts,
        hubbot_bin=args.hubbot_bin,
        bun_bin=args.bun_bin,
        prod_db=args.prod_db,
        json_out=args.json_out,
    )
    print(
        f"RSI suite: {scorecard['score']}/{scorecard['total']} scenarios passed "
        f"(mode={scorecard['mode']})",
        flush=True,
    )
    return 0 if scorecard["score"] == scorecard["total"] == SCENARIO_COUNT else 1


if __name__ == "__main__":
    sys.exit(main())
