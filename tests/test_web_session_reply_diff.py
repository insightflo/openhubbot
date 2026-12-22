"""Regression tests for issue #231: Muse0 relay must reply with ONLY the latest turn.

The relay used to post the entire cumulative chat thread (`current[before_count:]` /
`slice(before.length)` history dumps) whenever late-hydrating history inflated the
assistant node count. These tests pin the new contract:

- One shared JS constant `_TURN_EXTRACT_JS` used by BOTH Playwright and Ego.
- One shared Python helper `_poll_turn_candidate` used by BOTH
  `WebSessionAdapter._wait_for_reply` and `service_bridge.py`'s interruptible wait.
- User-message DOM anchoring with the mandatory `not in before_user_ids` filter and
  the safe fallback condition (single latest reply only, never a history join).
- Anchor-change reset (`last_candidate` cleared when the anchor moves or the
  candidate becomes empty) in all three wait loops.
- Real headless Chrome CDP runs of `_TURN_EXTRACT_JS` against fixed Muse fixtures —
  no Python `playwright` package required.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

import sys

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import service_adapters.web_session as web_session_module
import service_bridge
from service_adapters.base import IncomingTurn, NeedsLoginError
from service_adapters.web_session import (
    _TURN_EXTRACT_JS,
    WebSessionAdapter,
    _poll_turn_candidate,
    load_web_preset,
)
from service_bridge import TurnInterruptedError, build_adapter
from tests.test_service_bridge import _FakePage

MUSE_USER_SELECTORS = load_web_preset("muse")["user_selectors"]
MUSE_ASSISTANT_SELECTORS = load_web_preset("muse")["response_selectors"]
EXPECTED_USER_SELECTORS = [
    "[data-message-item='true'][data-message-role='user']",
    "[data-message-role='user']",
    "[data-message-author-role='user']",
]


def _snap(
    mode: str = "anchor",
    anchor_id: str | None = None,
    candidate: str = "",
    responses: list[str] | None = None,
    user_ids: list[str] | None = None,
    busy: bool = False,
) -> dict[str, Any]:
    """Build a full structured turn-extraction dict for the scripted fake page."""
    responses = list(responses or [])
    user_ids = list(user_ids or [])
    return {
        "mode": mode,
        "anchor_id": anchor_id,
        "candidate": candidate,
        "user_selector": MUSE_USER_SELECTORS[0] if user_ids else None,
        "assistant_selector": MUSE_ASSISTANT_SELECTORS[0] if responses else None,
        "user_count": len(user_ids),
        "assistant_count": len(responses),
        "responses": responses,
        "user_ids": list(user_ids),
        "_busy": busy,
    }


class _ScriptedMusePage(_FakePage):
    """Muse-like fake page whose turn-extract snapshots are scripted per poll.

    Before submit it serves `settle_snapshot` (the pre-submit DOM). After submit it
    pops post-submit snapshots in order (repeating the last one once the queue is
    exhausted) and records the poll args so tests can assert the shared contract.
    """

    def __init__(self, settle_snapshot: dict[str, Any], post_submit: list[dict[str, Any]]) -> None:
        super().__init__(url="https://muse.ai/")
        self._settle_snapshot = dict(settle_snapshot)
        self._post_submit = [dict(s) for s in post_submit]
        self._last_post: dict[str, Any] = {}
        self.turn_args: list[dict[str, Any]] = []
        self.evaluate_scripts: list[str] = []
        self.settle_polls = 0

    def _turn_extract_result(self, arg: Any) -> dict[str, Any]:
        if not self.submitted:
            self.settle_polls += 1
            return dict(self._settle_snapshot)
        snap = dict(self._post_submit.pop(0)) if self._post_submit else dict(self._last_post)
        self._last_post = snap
        self.busy = bool(snap.get("_busy", False))
        return snap

    def evaluate(self, script: str, arg: Any = None) -> Any:
        self.evaluate_scripts.append(script if isinstance(script, str) else "")
        if isinstance(script, str) and "peers-turn-extract" in script:
            if self.submitted:
                self.turn_args.append(arg if isinstance(arg, dict) else {})
            return self._turn_extract_result(arg)
        return self.body_text


class _ArgCapturePage(_FakePage):
    """Fake page that records (script, arg) pairs and returns a fixed result."""

    def __init__(self, result: Any) -> None:
        super().__init__(url="https://muse.ai/")
        self.result = result
        self.calls: list[tuple[str, Any]] = []

    def evaluate(self, script: str, arg: Any = None) -> Any:
        self.calls.append((script, arg))
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _free_tmp_dir(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


class TurnExtractSourceContractTests(unittest.TestCase):
    """Preset/source contracts: shared constant, zero history-dump code, selectors."""

    def test_muse_preset_user_selectors_are_narrow_and_prioritized(self) -> None:
        self.assertEqual(MUSE_USER_SELECTORS, EXPECTED_USER_SELECTORS)
        for sel in MUSE_USER_SELECTORS:
            self.assertNotIn(",", sel, "user_selectors must never be comma-merged")
            self.assertNotIn("data-testid", sel, "user_selectors must never use data-testid")

    def test_web_session_adapter_defaults_match_preset(self) -> None:
        tmp = _free_tmp_dir("muse-default-")
        try:
            generic = WebSessionAdapter("GenericWeb", tmp / "generic", {"driver": "playwright"})
            self.assertEqual(list(generic.user_selectors), EXPECTED_USER_SELECTORS)
            muse = WebSessionAdapter("Muse", tmp / "muse", {"preset": "muse", "driver": "playwright"})
            self.assertEqual(muse.user_selectors, MUSE_USER_SELECTORS)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_zero_history_dump_code_left_in_playwright_ego_or_bridge(self) -> None:
        for rel in ("service_adapters/web_session.py", "service_bridge.py"):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("current[before_count:]", f"{rel} still slices the response list")
            self.assertNotIn(".slice(before.length)", f"{rel} still dumps history in JS")
            self.assertNotIn("curList.slice(", f"{rel} still dumps history in JS")

    def test_shared_js_constant_and_shared_python_helper_wiring(self) -> None:
        self.assertIn("peers-turn-extract", _TURN_EXTRACT_JS)
        self.assertIn("beforeUserIds", _TURN_EXTRACT_JS)
        self.assertIn("compareDocumentPosition", _TURN_EXTRACT_JS)
        self.assertIn("사용자 메시지|User message|You", _TURN_EXTRACT_JS)
        web_src = (REPO_ROOT / "service_adapters" / "web_session.py").read_text(encoding="utf-8")
        self.assertIn("_TURN_EXTRACT_JS", web_src)
        bridge_src = (REPO_ROOT / "service_bridge.py").read_text(encoding="utf-8")
        self.assertIn("_poll_turn_candidate", bridge_src, "service_bridge must use the shared poll helper")
        self.assertIn(
            "from service_adapters.web_session import _log_turn_timeout_diag, _poll_turn_candidate",
            bridge_src,
        )


class PollTurnCandidateTests(unittest.TestCase):
    def test_poll_passes_shared_js_and_args_and_returns_dict(self) -> None:
        payload = _snap(mode="anchor", anchor_id="u9", candidate="최신 답변", responses=["이전", "최신 답변"], user_ids=["u1", "u9"])
        page = _ArgCapturePage(payload)
        result = _poll_turn_candidate(
            page,
            user_selectors=EXPECTED_USER_SELECTORS,
            assistant_selectors=["article"],
            before_user_ids=["u1"],
            before_responses=["이전"],
            turn_text="질문",
            prompt_text="질문",
            user_mode=True,
        )
        self.assertEqual(result, payload)
        self.assertEqual(len(page.calls), 1)
        script, arg = page.calls[0]
        self.assertEqual(script, _TURN_EXTRACT_JS, "must evaluate the single shared JS constant")
        self.assertEqual(arg["userSelectors"], EXPECTED_USER_SELECTORS)
        self.assertEqual(arg["assistantSelectors"], ["article"])
        self.assertEqual(arg["beforeUserIds"], ["u1"])
        self.assertEqual(arg["beforeCount"], 1)
        self.assertEqual(arg["beforeLast"], "이전")
        self.assertEqual(arg["turnText"], "질문")
        self.assertEqual(arg["promptText"], "질문")
        self.assertTrue(arg["userMode"])

    def test_poll_returns_empty_and_retries_when_evaluate_raises(self) -> None:
        page = _ArgCapturePage(RuntimeError("evaluate exploded mid-hydration"))
        result = _poll_turn_candidate(
            page,
            user_selectors=EXPECTED_USER_SELECTORS,
            assistant_selectors=["article"],
            before_user_ids=[],
            before_responses=[],
            turn_text="질문",
        )
        self.assertEqual(result, {})

    def test_poll_falls_back_to_prompt_text_for_matching(self) -> None:
        page = _ArgCapturePage(_snap())
        _poll_turn_candidate(page, user_selectors=[], assistant_selectors=[], before_user_ids=[], before_responses=[], turn_text="", prompt_text="프롬프트")
        self.assertEqual(page.calls[0][1]["turnText"], "프롬프트")


class WebSessionHandleTurnReplyDiffTests(unittest.TestCase):
    """WebSessionAdapter.handle_turn() (muse hybrid flow) reply-isolation tests."""

    def setUp(self) -> None:
        self.tmp = _free_tmp_dir("muse-reply-diff-")

    def tearDown(self) -> None:
        pool_cls = getattr(web_session_module, "SharedPlaywrightBrowserPool", None)
        if pool_cls is not None:
            try:
                pool_cls.shared().close()
            except Exception:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _adapter(self, subdir: str = "muse", **cfg: Any) -> WebSessionAdapter:
        base: dict[str, Any] = {
            "preset": "muse",
            "driver": "playwright",
            "stable_ms": 100,
            "response_timeout_seconds": 8,
        }
        base.update(cfg)
        return WebSessionAdapter("Muse", self.tmp / subdir, base)

    def test_handle_turn_isolates_only_the_latest_turn_reply(self) -> None:
        adapter = self._adapter()
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 턴 답변"], user_ids=["u1"]),
            post_submit=[
                _snap(anchor_id="u2", candidate="새 턴 응답 스트리밍 중", responses=["이전 턴 답변", "새 턴 응답 스트리밍 중"], user_ids=["u1", "u2"], busy=True),
                _snap(anchor_id="u2", candidate="새 턴 응답 완료", responses=["이전 턴 답변", "새 턴 응답 완료"], user_ids=["u1", "u2"], busy=False),
            ],
        )
        adapter._page = page

        reply = adapter.handle_turn(IncomingTurn(message_id=1, from_id="ceo", from_alias="CEO", text="이번 턴 질문"))

        self.assertEqual(reply.text, "새 턴 응답 완료")
        self.assertNotIn("이전 턴 답변", reply.text)
        self.assertEqual(page.filled, ["이번 턴 질문"])
        self.assertTrue(page.turn_args, "post-submit polls must go through the shared JS")
        first_args = page.turn_args[0]
        self.assertEqual(first_args["beforeUserIds"], ["u1"])
        self.assertEqual(first_args["beforeCount"], 1)
        self.assertEqual(first_args["beforeLast"], "이전 턴 답변")
        self.assertEqual(first_args["turnText"], "이번 턴 질문")
        self.assertTrue(first_args["userMode"], "had_user_nodes must lock the anchor path")
        meta = json.loads((self.tmp / "muse" / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["status"], "ok")

    def test_handle_turn_anchor_change_resets_last_candidate(self) -> None:
        adapter = self._adapter("muse-anchor")
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 턴 답변"], user_ids=["u1"]),
            post_submit=[
                _snap(anchor_id="u2", candidate="이전 앵커 부분 응답 A", responses=["이전 턴 답변", "이전 앵커 부분 응답 A"], user_ids=["u1", "u2"], busy=True),
                _snap(anchor_id="u2", candidate="이전 앵커 응답 A 진행", responses=["이전 턴 답변", "이전 앵커 응답 A 진행"], user_ids=["u1", "u2"], busy=True),
                _snap(anchor_id="u3", candidate="새 앵커 응답 B", responses=["이전 턴 답변", "새 앵커 응답 B"], user_ids=["u1", "u2", "u3"], busy=False),
                _snap(anchor_id="u3", candidate="새 앵커 응답 B", responses=["이전 턴 답변", "새 앵커 응답 B"], user_ids=["u1", "u2", "u3"], busy=False),
            ],
        )
        adapter._page = page

        reply = adapter.handle_turn(IncomingTurn(message_id=2, from_id="ceo", from_alias="CEO", text="앵커 변경 턴"))

        self.assertEqual(reply.text, "새 앵커 응답 B")
        self.assertNotIn("이전 앵커", reply.text)

    def test_handle_turn_empty_candidate_resets_stale_last_candidate(self) -> None:
        adapter = self._adapter("muse-empty")
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 턴 답변"], user_ids=["u1"]),
            post_submit=[
                # Poll 1 yields a stale candidate; poll 2 returns empty (re-render).
                # Without the reset, the loop would return the stale poll-1 candidate.
                _snap(anchor_id="u2", candidate="스테일 후보 A", responses=["이전 턴 답변"], user_ids=["u1", "u2"], busy=False),
                _snap(anchor_id="u2", candidate="", responses=["이전 턴 답변"], user_ids=["u1", "u2"], busy=False),
                _snap(anchor_id="u2", candidate="리렌더 후 새 후보 B", responses=["이전 턴 답변", "리렌더 후 새 후보 B"], user_ids=["u1", "u2"], busy=False),
                _snap(anchor_id="u2", candidate="리렌더 후 새 후보 B", responses=["이전 턴 답변", "리렌더 후 새 후보 B"], user_ids=["u1", "u2"], busy=False),
            ],
        )
        adapter._page = page

        reply = adapter.handle_turn(IncomingTurn(message_id=3, from_id="ceo", from_alias="CEO", text="빈 후보 리셋 턴"))

        self.assertEqual(reply.text, "리렌더 후 새 후보 B")
        self.assertNotIn("스테일 후보 A", reply.text)

    def test_handle_turn_keeps_original_four_arg_wait_call_signature(self) -> None:
        """Gate 3: an old 4-arg _wait_for_reply monkey-patch must not raise TypeError."""
        adapter = self._adapter("muse-oldpatch")
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 턴 답변"], user_ids=["u1"]),
            post_submit=[
                _snap(anchor_id="u2", candidate="새 응답", responses=["이전 턴 답변", "새 응답"], user_ids=["u1", "u2"])
            ],
        )
        adapter._page = page
        seen: dict[str, Any] = {}

        def _old_four_arg_wait(page_arg, before_responses, prompt_text, on_progress=None):
            seen["page"] = page_arg
            seen["before"] = list(before_responses)
            seen["prompt_text"] = prompt_text
            seen["on_progress"] = on_progress
            seen["ctx"] = dict(adapter._current_turn_ctx or {})
            return "구형 4인자 패치 응답"

        adapter._wait_for_reply = _old_four_arg_wait  # type: ignore[method-assign]
        reply = adapter.handle_turn(
            IncomingTurn(message_id=8, from_id="ceo", from_alias="CEO", text="이번 턴 질문")
        )

        self.assertEqual(reply.text, "구형 4인자 패치 응답")
        self.assertEqual(seen["before"], ["이전 턴 답변"])
        self.assertEqual(seen["prompt_text"], "이번 턴 질문")
        ctx = seen["ctx"]
        self.assertEqual(ctx.get("before_user_ids"), ["u1"])
        self.assertTrue(ctx.get("had_user_nodes"))
        self.assertEqual(ctx.get("turn_text"), "이번 턴 질문")
        self.assertTrue(ctx.get("turn_token"), "per-turn stamp token must be stored in ctx")
        self.assertIsNone(adapter._current_turn_ctx, "turn ctx must be cleared in finally")
        self.assertTrue(
            any("peers-stamp-user-nodes" in str(s) for s in page.evaluate_scripts),
            "handle_turn must stamp pre-existing user nodes before submit",
        )

    def test_handle_turn_stamps_user_nodes_before_submit_and_merges_ids(self) -> None:
        adapter = self._adapter("muse-stamp")
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 답변"], user_ids=["u1"]),
            post_submit=[_snap(anchor_id="u2", candidate="새 답변", responses=["이전 답변", "새 답변"], user_ids=["u1", "u2"])],
        )
        adapter._page = page
        seen: dict[str, Any] = {}

        def _fake_stamp(page_arg, turn_token):
            seen["submitted_at_stamp"] = page_arg.submitted
            seen["turn_token"] = turn_token
            return ["u1-stamped"]

        def _wait(page_arg, before_responses, prompt_text, on_progress=None):
            seen["ctx"] = dict(adapter._current_turn_ctx or {})
            return "스탬프 응답"

        adapter._stamp_user_nodes = _fake_stamp  # type: ignore[method-assign]
        adapter._wait_for_reply = _wait  # type: ignore[method-assign]
        reply = adapter.handle_turn(
            IncomingTurn(message_id=9, from_id="ceo", from_alias="CEO", text="스탬프 턴")
        )

        self.assertEqual(reply.text, "스탬프 응답")
        self.assertFalse(seen["submitted_at_stamp"], "stamp must run before submit")
        self.assertTrue(seen["turn_token"])
        self.assertEqual(seen["ctx"].get("turn_token"), seen["turn_token"])
        self.assertEqual(seen["ctx"].get("before_user_ids"), ["u1", "u1-stamped"])

    def test_handle_turn_timeout_logs_selectors_and_counts_never_body(self) -> None:
        adapter = self._adapter("muse-timeout", response_timeout_seconds=1)
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 답변"], user_ids=["u1"]),
            post_submit=[
                _snap(anchor_id=None, candidate="", responses=["이전 답변"], user_ids=["u1", "u2"], busy=False),
            ],
        )
        adapter._page = page

        prompt = "절대 매칭되지 않는 프롬프트"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(TimeoutError):
                adapter.handle_turn(IncomingTurn(message_id=4, from_id="ceo", from_alias="CEO", text=prompt))

        out = buf.getvalue()
        self.assertIn("reply timeout", out)
        self.assertIn("user_selector", out)
        self.assertIn("assistant_selector", out)
        self.assertIn("user_count=2", out)
        self.assertIn("assistant_count=1", out)
        self.assertNotIn("이전 답변", out, "timeout log must never contain message bodies")
        self.assertNotIn(prompt, out, "timeout log must never contain message bodies")
        self.assertIsNone(adapter._current_turn_ctx, "turn ctx must be cleared even on timeout")


class ServiceBridgeInterruptibleReplyDiffTests(unittest.TestCase):
    """build_adapter("web") + ensure_adapter_interrupt reply-isolation tests."""

    def setUp(self) -> None:
        self.tmp = _free_tmp_dir("muse-bridge-diff-")

    def tearDown(self) -> None:
        pool_cls = getattr(web_session_module, "SharedPlaywrightBrowserPool", None)
        if pool_cls is not None:
            try:
                pool_cls.shared().close()
            except Exception:
                pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build(self, subdir: str, **cfg: Any) -> Any:
        base: dict[str, Any] = {
            "driver": "playwright",
            "stable_ms": 100,
            "response_timeout_seconds": 8,
        }
        base.update(cfg)
        return build_adapter("web", "Muse", self.tmp / subdir, preset="muse", config=base)

    def test_build_adapter_wraps_wait_and_isolates_latest_reply(self) -> None:
        adapter = self._build("built")
        self.assertTrue(getattr(adapter, "_interrupt_wait_wrapped", False))
        self.assertEqual(adapter.user_selectors, MUSE_USER_SELECTORS)

        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["누적된 이전 답변"], user_ids=["u1"]),
            post_submit=[
                _snap(anchor_id="u2", candidate="브리지 새 턴 응답", responses=["누적된 이전 답변", "브리지 새 턴 응답"], user_ids=["u1", "u2"], busy=True),
                _snap(anchor_id="u2", candidate="브리지 새 턴 응답", responses=["누적된 이전 답변", "브리지 새 턴 응답"], user_ids=["u1", "u2"], busy=False),
            ],
        )
        adapter._page = page

        reply = adapter.handle_turn(IncomingTurn(message_id=5, from_id="ceo", from_alias="CEO", text="브리지 턴"))

        self.assertEqual(reply.text, "브리지 새 턴 응답")
        self.assertNotIn("누적된 이전 답변", reply.text)

    def test_wrapped_wait_reads_turn_ctx_with_only_four_args(self) -> None:
        """Bridge wrapper must consume adapter._current_turn_ctx without kwargs."""
        adapter = self._build("built-ctx")
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 답변"], user_ids=["u1"]),
            post_submit=[
                _snap(anchor_id="u2", candidate="새 답변", responses=["이전 답변", "새 답변"], user_ids=["u1", "u2"])
            ],
        )
        page.submitted = True
        adapter._current_turn_ctx = {
            "before_user_ids": ["u1"],
            "had_user_nodes": True,
            "turn_text": "이번 턴 질문",
            "turn_token": "tok-bridge-1",
        }

        reply = adapter._wait_for_reply(page, ["이전 답변"], "이번 턴 질문", None)

        self.assertEqual(reply, "새 답변")
        args = page.turn_args[0]
        self.assertEqual(args["beforeUserIds"], ["u1"])
        self.assertEqual(args["turnText"], "이번 턴 질문")
        self.assertEqual(args["turnToken"], "tok-bridge-1")
        self.assertTrue(args["userMode"])

    def test_wrapped_wait_raises_turn_interrupted_when_cancelled(self) -> None:
        adapter = self._build("built-int")
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 답변"], user_ids=["u1"]),
            post_submit=[_snap(anchor_id=None, candidate="", responses=["이전 답변"], user_ids=["u1", "u2"])],
        )
        adapter._page = page
        adapter.cancel_event.set()

        with self.assertRaises(TurnInterruptedError):
            adapter.handle_turn(IncomingTurn(message_id=6, from_id="ceo", from_alias="CEO", text="중단될 턴"))

    def test_wrapped_wait_timeout_log_uses_shared_diag_helper(self) -> None:
        adapter = self._build("built-timeout", response_timeout_seconds=1)
        page = _ScriptedMusePage(
            settle_snapshot=_snap(responses=["이전 답변"], user_ids=["u1"]),
            post_submit=[_snap(anchor_id=None, candidate="", responses=["이전 답변"], user_ids=["u1", "u2"])],
        )
        adapter._page = page

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(TimeoutError):
                adapter.handle_turn(IncomingTurn(message_id=7, from_id="ceo", from_alias="CEO", text="타임아웃 턴"))

        out = buf.getvalue()
        self.assertIn("reply timeout", out)
        self.assertIn("user_count=2", out)
        self.assertNotIn("이전 답변", out)


class EgoTurnExtractParityTests(unittest.TestCase):
    """Ego Lite driver must embed the same shared JS with the same turn contract."""

    def setUp(self) -> None:
        self.tmp = _free_tmp_dir("muse-ego-diff-")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _ego_adapter(self, subdir: str = "ego") -> WebSessionAdapter:
        adapter = WebSessionAdapter("Muse", self.tmp / subdir, {"preset": "muse", "driver": "ego"})
        adapter.ego_bin = "/usr/local/bin/ego-browser"
        return adapter

    def test_ego_script_embeds_shared_turn_extract_js_without_history_dump(self) -> None:
        adapter = self._ego_adapter()
        captured: dict[str, str] = {}

        def _capture(script: str, timeout: float = 0.0) -> dict[str, Any]:
            captured["script"] = script
            return {"ok": True, "spaceId": 5, "reply": "Ego 최신 턴 답변"}

        adapter._run_ego_script = _capture
        reply = adapter.handle_turn(IncomingTurn(message_id=1, from_id="ceo", from_alias="CEO", text="계속"))

        self.assertEqual(reply.text, "Ego 최신 턴 답변")
        script = captured["script"]
        self.assertIn(_TURN_EXTRACT_JS, script, "Ego script must embed the shared JS constant verbatim")
        self.assertIn("TURN_EXTRACT", script)
        self.assertIn("lastAnchorId", script, "Ego loop must track anchor changes")
        self.assertIn("beforeUserIds", script, "Ego loop must filter by before_user_ids")
        self.assertIn("STAMP_USER_NODES", script, "Ego loop must embed the pre-submit user-node stamp")
        self.assertIn("peers-stamp-user-nodes", script)
        self.assertIn("turnToken", script, "Ego poll args must carry the per-turn stamp token")
        self.assertIn("settleMaxMs", script, "Ego loop must run the pre-submit hydration settle")
        self.assertNotIn(".slice(before.length)", script)
        self.assertNotIn("curList.slice(", script)
        self.assertNotIn("readResponses", script, "the old Ego history-dump helper must be gone")

    def test_ego_timeout_logs_diag_selectors_and_counts_never_body(self) -> None:
        adapter = self._ego_adapter("ego-timeout")
        diag = {
            "mode": "anchor",
            "user_selector": MUSE_USER_SELECTORS[1],
            "assistant_selector": MUSE_ASSISTANT_SELECTORS[1],
            "user_count": 3,
            "assistant_count": 3,
        }
        adapter._run_ego_script = lambda _s, timeout=0.0: {"ok": False, "spaceId": 5, "reply": "", "diag": diag}

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            with self.assertRaises(TimeoutError):
                adapter.handle_turn(IncomingTurn(message_id=2, from_id="ceo", from_alias="CEO", text="타임아웃 계속"))

        out = buf.getvalue()
        self.assertIn("reply timeout", out)
        self.assertIn("ego", out)
        self.assertIn("user_count=3", out)
        self.assertIn("assistant_count=3", out)
        self.assertNotIn("타임아웃 계속", out, "timeout log must never contain message bodies")

    def test_ego_needs_login_still_raises_with_reason(self) -> None:
        adapter = self._ego_adapter("ego-login")
        adapter._run_ego_script = lambda _s, timeout=0.0: {
            "ok": False,
            "spaceId": 9,
            "needsLogin": True,
            "reason": "Redirected to Google OAuth",
        }
        with self.assertRaises(NeedsLoginError):
            adapter.handle_turn(IncomingTurn(message_id=3, from_id="ceo", from_alias="CEO", text="로그인 필요 턴"))


# ---------------------------------------------------------------------------
# Real headless Chrome CDP tests: run _TURN_EXTRACT_JS against fixed Muse HTML
# fixtures (no Python playwright package required — local Chrome + Node only).
# ---------------------------------------------------------------------------


def _find_chrome_binary() -> str | None:
    env_bin = os.environ.get("CHROME_BIN") or os.environ.get("CHROMIUM_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def _user_node(uid: str, body_html: str) -> str:
    return (
        f'<div data-message-item="true" data-message-role="user" data-message-id="{uid}">'
        '<span data-message-accessibility-surrogate="true">You:</span>'
        f'<div class="msg-body">{body_html}</div>'
        '<button type="button" aria-label="More options">⋯</button>'
        "</div>"
    )


def _assistant_node(aid: str, body_html: str, buttons_html: str = "") -> str:
    return (
        f'<div data-message-item="true" data-message-role="assistant" data-message-id="{aid}">'
        '<span data-message-accessibility-surrogate="true">Assistant message:</span>'
        f'<div class="msg-body">{body_html}</div>'
        f"{buttons_html}"
        "</div>"
    )


def _fixture_doc(body: str) -> str:
    return (
        "<!doctype html>\n"
        '<html lang="ko"><head><meta charset="utf-8">'
        "<style>body{font-family:sans-serif;margin:16px}button{margin:2px;padding:4px 8px}</style>"
        '</head><body><main id="chat">'
        + body
        + "</main></body></html>"
    )


_CDPTurnExtractHarnessJS = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chromeBin = process.argv[2];
const manifestPath = process.argv[3];

function launchChrome(userDataDir) {
  return new Promise((resolve, reject) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--remote-debugging-port=0',
      `--user-data-dir=${userDataDir}`,
      'about:blank',
    ];
    const env = { ...process.env };
    if (process.platform === 'linux') {
      args.push('--no-sandbox', '--disable-dev-shm-usage');
      env.DBUS_SESSION_BUS_ADDRESS = '/dev/null';
    }
    const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'], env });
    let stderr = '';
    const timer = setTimeout(() => {
      try { proc.kill('SIGKILL'); } catch {}
      reject(new Error('Chrome startup timed out. stderr=' + stderr));
    }, 45000);
    proc.stderr.on('data', chunk => {
      stderr += chunk.toString('utf8');
      const m = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) {
        clearTimeout(timer);
        resolve({ proc, wsBrowserUrl: m[1] });
      }
    });
    proc.on('exit', code => {
      clearTimeout(timer);
      reject(new Error('Chrome exited early code=' + code + ' stderr=' + stderr));
    });
  });
}

class CDP {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString('utf8'));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      }
    });
  }
  send(method, params = {}, sessionId = undefined) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }
}

function connectWs(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.addEventListener('open', () => resolve(ws));
    ws.addEventListener('error', err => reject(new Error('WebSocket error: ' + err.message)));
  });
}

const TURN_EXTRACT = __TURN_EXTRACT_JS__;

(async () => {
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'muse-turn-cdp-'));
  let proc = null;
  try {
    const launched = await launchChrome(userDataDir);
    proc = launched.proc;
    const ws = await connectWs(launched.wsBrowserUrl);
    const cdp = new CDP(ws);

    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);

    const results = {};
    for (const fx of manifest.fixtures) {
      await cdp.send('Page.navigate', { url: 'file://' + encodeURI(fx.file) }, sessionId);
      for (let i = 0; i < 40; i++) {
        const ready = await cdp.send('Runtime.evaluate', {
          expression: 'document.readyState === "complete"',
          returnByValue: true,
        }, sessionId);
        if (ready.result && ready.result.value) break;
        await new Promise(r => setTimeout(r, 50));
      }
      const expression = '(' + TURN_EXTRACT + ')(' + JSON.stringify(fx.args) + ')';
      const evalRes = await cdp.send('Runtime.evaluate', { expression, returnByValue: true }, sessionId);
      if (evalRes.exceptionDetails) {
        throw new Error('Fixture ' + fx.name + ' failed: ' + JSON.stringify(evalRes.exceptionDetails));
      }
      results[fx.name] = evalRes.result.value;
    }

    ws.close();
    console.log('PEERS_TURN_JSON:' + JSON.stringify(results));
  } finally {
    if (proc) {
      try { proc.kill('SIGTERM'); } catch {}
      await new Promise(r => setTimeout(r, 150));
      try { proc.kill('SIGKILL'); } catch {}
    }
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
  }
})().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


def _base_args(**overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "userSelectors": MUSE_USER_SELECTORS,
        "assistantSelectors": MUSE_ASSISTANT_SELECTORS,
        "beforeUserIds": [],
        "beforeCount": 0,
        "beforeLast": "",
        "turnText": "",
        "promptText": "",
        "userMode": False,
    }
    args.update(overrides)
    return args


def _build_fixtures(tmp: Path) -> list[dict[str, Any]]:
    """Fixed Muse-like HTML fixtures for every issue #231 scenario."""
    fixtures: list[dict[str, Any]] = []

    def add(name: str, body: str, args: dict[str, Any]) -> None:
        file_path = tmp / f"{name}.html"
        file_path.write_text(_fixture_doc(body), encoding="utf-8")
        fixtures.append({"name": name, "file": str(file_path), "args": args})

    # 1) Late-hydrating 10-message history after before=[] (older identical "계속"):
    #    only the NEW reply after the rightmost matching user node is returned.
    add(
        "hydrate_after_empty_before",
        "".join([
            _user_node("u1", "계속"),
            _assistant_node("a1", "네"),
            _user_node("u2", "첫 번째 분석을 시작해줘"),
            _assistant_node("a2", "분석 결과 1"),
            _user_node("u3", "계속"),
            _assistant_node("a3", "네"),
            _user_node("u4", "지난주 요약해줘"),
            _assistant_node("a4", "지난주 요약입니다"),
            _user_node("u5", "계속"),
            _assistant_node("a5", "이번 턴의 새 답변입니다"),
        ]),
        _base_args(beforeUserIds=[], beforeCount=0, beforeLast="", turnText="계속", promptText="계속"),
    )

    # 2) Repeated identical short prompt + repeated identical reply:
    #    mandatory not-in-before_user_ids isolates the new turn only.
    add(
        "repeated_identical_prompt_reply",
        "".join([
            _user_node("u1", "계속"),
            _assistant_node("a1", "네"),
            _user_node("u2", "계속"),
            _assistant_node("a2", "네"),
        ]),
        _base_args(beforeUserIds=["u1"], beforeCount=1, beforeLast="네", turnText="계속", promptText="계속"),
    )

    # 3) Multiline + markdown prompt with a [peers-bridge ...] header the site does
    #    not render: the anchor still matches on the stripped core text.
    add(
        "multiline_markdown_prompt",
        "".join([
            _user_node("u1", "이전 질문"),
            _assistant_node("a1", "이전 답변"),
            _user_node("u2", "<strong>bold</strong><br><code>code</code>"),
            _assistant_node("a2", "마크다운 프롬프트에 대한 답변"),
        ]),
        _base_args(
            beforeUserIds=["u1"],
            beforeCount=1,
            beforeLast="이전 답변",
            turnText="[peers-bridge CEO @ grp:muse]\n**bold**\n`code`",
            promptText="[peers-bridge CEO @ grp:muse]\n**bold**\n`code`",
        ),
    )

    # 4) [선택지] (one enabled, one disabled) on the PREVIOUS assistant node:
    #    the anchor and the new reply are unaffected.
    add(
        "choices_on_previous_assistant",
        "".join([
            _user_node("u1", "계속"),
            _assistant_node(
                "a1",
                "다음 항목을 선택하세요",
                '<button type="button" class="choice">첫 번째 선택지</button>'
                '<button type="button" class="choice" disabled>두 번째 선택지</button>',
            ),
            _user_node("u2", "계속"),
            _assistant_node("a2", "네"),
        ]),
        _base_args(beforeUserIds=["u1"], beforeCount=1, beforeLast="다음 항목을 선택하세요", turnText="계속", promptText="계속"),
    )

    # 5) Missing anchor: nothing matches the turn text -> candidate stays "" and
    #    the history is never dumped.
    add(
        "missing_anchor_returns_empty",
        "".join([
            _user_node("u1", "완전히 다른 질문"),
            _assistant_node("a1", "이전 답변"),
            _user_node("u2", "또 다른 질문"),
            _assistant_node("a2", "또 다른 답변"),
        ]),
        _base_args(beforeUserIds=["u1"], beforeCount=1, beforeLast="이전 답변", turnText="이번에는 없는 프롬프트", promptText="이번에는 없는 프롬프트"),
    )

    # 6a) Fallback (0 user-selector nodes): 0 -> 1 succeeds.
    add(
        "fallback_zero_to_one",
        _assistant_node("a1", "유일한 첫 답변"),
        _base_args(beforeCount=0, beforeLast="", turnText="질문", promptText="질문"),
    )

    # 6b) Fallback: 0 -> 5 hydration is blocked (never dumps the hydrated history).
    add(
        "fallback_zero_to_five_blocked",
        "".join([
            _assistant_node("a1", " hydrated 1"),
            _assistant_node("a2", "hydrated 2"),
            _assistant_node("a3", "hydrated 3"),
            _assistant_node("a4", "hydrated 4"),
            _assistant_node("a5", "hydrated 5"),
        ]),
        _base_args(beforeCount=0, beforeLast="", turnText="질문", promptText="질문"),
    )

    # 6c) Fallback: before>0 and current>before returns ONLY current[-1] even when
    #     it is identical to the previous reply text.
    add(
        "fallback_grew_returns_single_latest",
        "".join([
            _assistant_node("a1", "네"),
            _assistant_node("a2", "네"),
        ]),
        _base_args(beforeCount=1, beforeLast="네", turnText="계속", promptText="계속"),
    )

    # 6d) Fallback: same count but a changed latest (not the echoed prompt) returns it.
    add(
        "fallback_same_count_changed_last",
        _assistant_node("a1", "수정된 최신 답변"),
        _base_args(beforeCount=1, beforeLast="이전 답변", turnText="질문", promptText="질문"),
    )

    # 6e) Fallback: prompt echo is never returned as a reply.
    add(
        "fallback_prompt_echo_blocked",
        _assistant_node("a1", "질문"),
        _base_args(beforeCount=1, beforeLast="이전 답변", turnText="질문", promptText="질문"),
    )

    # 7) User-mode lock: user nodes were seen before, so even a would-be 0->1
    #    fallback condition must never fire.
    add(
        "user_mode_lock_never_falls_back",
        _assistant_node("a1", "유일한 첫 답변"),
        _base_args(beforeCount=0, beforeLast="", turnText="질문", promptText="질문", userMode=True),
    )

    # 8) Markdown list & link normalization: rendered DOM text must match the raw
    #    markdown prompt (`- 항목` + `[문서](https://example.com)`).
    add(
        "markdown_list_links_normalized",
        "".join([
            _user_node("u1", "이전 질문"),
            _assistant_node("a1", "이전 답변"),
            _user_node("u2", '<ul><li>항목</li></ul><a href="https://example.com">문서</a>'),
            _assistant_node("a2", "목록과 링크 답변"),
        ]),
        _base_args(
            beforeUserIds=["u1"],
            beforeCount=1,
            beforeLast="이전 답변",
            turnText="- 항목\n[문서](https://example.com)",
            promptText="- 항목\n[문서](https://example.com)",
        ),
    )

    return fixtures


def _run_turn_extract_fixtures(tmp: Path, fixtures: list[dict[str, Any]]) -> dict[str, Any]:
    """Run the shared _TURN_EXTRACT_JS in real headless Chrome CDP against fixtures."""
    chrome = _find_chrome_binary()
    node = shutil.which("node")
    if chrome is None or node is None:
        # Zero-skipped policy: local Chrome CDP + Node are part of the contract.
        raise AssertionError(
            f"local Chrome CDP + node are required for turn-extract fixtures "
            f"(chrome={chrome!r}, node={node!r})"
        )
    manifest_path = tmp / "manifest.json"
    manifest_path.write_text(json.dumps({"fixtures": fixtures}, ensure_ascii=False), encoding="utf-8")
    harness_js = _CDPTurnExtractHarnessJS.replace("__TURN_EXTRACT_JS__", _TURN_EXTRACT_JS)
    js_path = tmp / "run_cdp.js"
    js_path.write_text(harness_js, encoding="utf-8")
    proc = subprocess.run(
        [node, str(js_path), chrome, str(manifest_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Headless Chrome CDP turn-extract harness failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    marker = "PEERS_TURN_JSON:"
    json_line = None
    for line in reversed((proc.stdout or "").splitlines()):
        if line.startswith(marker):
            json_line = line[len(marker):]
            break
    if json_line is None:
        raise AssertionError(f"harness produced no result JSON:\n{proc.stdout}\n{proc.stderr}")
    return json.loads(json_line or "{}")


class MuseTurnExtractChromeCDPTests(unittest.TestCase):
    """Run the real _TURN_EXTRACT_JS in headless Chrome CDP against Muse fixtures."""

    def test_turn_extract_fixtures(self) -> None:
        with tempfile.TemporaryDirectory(prefix="muse_turn_fixtures_") as tmp_str:
            tmp = Path(tmp_str)
            results = _run_turn_extract_fixtures(tmp, _build_fixtures(tmp))

        # 1) Late hydration after before=[]: ONLY the new reply is isolated.
        r = results["hydrate_after_empty_before"]
        self.assertEqual(r["mode"], "anchor")
        self.assertEqual(r["anchor_id"], "u5")
        self.assertEqual(r["candidate"], "이번 턴의 새 답변입니다")
        self.assertEqual(r["user_count"], 5)
        self.assertEqual(r["assistant_count"], 5)
        self.assertEqual(r["user_ids"], ["u1", "u2", "u3", "u4", "u5"])
        self.assertEqual(len(r["responses"]), 5)
        self.assertNotIn("지난주 요약입니다", r["candidate"])
        self.assertNotIn("분석 결과 1", r["candidate"])
        self.assertNotIn("네\n\n", r["candidate"])

        # 2) Repeated identical prompt/reply: the new turn only, never a join.
        r = results["repeated_identical_prompt_reply"]
        self.assertEqual(r["mode"], "anchor")
        self.assertEqual(r["anchor_id"], "u2")
        self.assertEqual(r["candidate"], "네")
        self.assertNotEqual(r["candidate"], "네\n\n네")

        # 3) Multiline + markdown prompt with unrendered [peers-bridge] header.
        r = results["multiline_markdown_prompt"]
        self.assertEqual(r["mode"], "anchor")
        self.assertEqual(r["anchor_id"], "u2")
        self.assertEqual(r["candidate"], "마크다운 프롬프트에 대한 답변")
        self.assertNotIn("이전 답변", r["candidate"])

        # 4) [선택지] disabled on the previous assistant node: anchor unaffected.
        r = results["choices_on_previous_assistant"]
        self.assertEqual(r["mode"], "anchor")
        self.assertEqual(r["anchor_id"], "u2")
        self.assertEqual(r["candidate"], "네")
        prev = r["responses"][0]
        self.assertIn("[선택지]", prev)
        self.assertIn("- 첫 번째 선택지", prev)
        self.assertNotIn("네\n\n다음 항목", r["candidate"])

        # 5) Missing anchor: "" and never a history dump.
        r = results["missing_anchor_returns_empty"]
        self.assertEqual(r["mode"], "anchor")
        self.assertIsNone(r["anchor_id"])
        self.assertEqual(r["candidate"], "")
        self.assertEqual(r["assistant_count"], 2)
        self.assertTrue(r["responses"], "history exists but must never be dumped")

        # 6a) Fallback 0 -> 1 succeeds.
        r = results["fallback_zero_to_one"]
        self.assertEqual(r["mode"], "fallback")
        self.assertEqual(r["candidate"], "유일한 첫 답변")

        # 6b) Fallback 0 -> 5 hydration blocked.
        r = results["fallback_zero_to_five_blocked"]
        self.assertEqual(r["mode"], "fallback")
        self.assertEqual(r["candidate"], "")
        self.assertEqual(r["assistant_count"], 5)

        # 6c) Fallback grew: single current[-1] even when identical to before_last.
        r = results["fallback_grew_returns_single_latest"]
        self.assertEqual(r["mode"], "fallback")
        self.assertEqual(r["candidate"], "네")
        self.assertNotEqual(r["candidate"], "네\n\n네")

        # 6d) Fallback same-count changed last.
        r = results["fallback_same_count_changed_last"]
        self.assertEqual(r["candidate"], "수정된 최신 답변")

        # 6e) Fallback prompt echo blocked.
        r = results["fallback_prompt_echo_blocked"]
        self.assertEqual(r["candidate"], "")

        # 7) User-mode lock never falls back.
        r = results["user_mode_lock_never_falls_back"]
        self.assertEqual(r["mode"], "anchor")
        self.assertEqual(r["candidate"], "")

        # 8) Markdown list bullet and link syntax normalize to rendered DOM text.
        r = results["markdown_list_links_normalized"]
        self.assertEqual(r["mode"], "anchor")
        self.assertEqual(r["anchor_id"], "u2")
        self.assertEqual(r["candidate"], "목록과 링크 답변")
        self.assertNotIn("이전 답변", r["candidate"])

    def test_idless_before_new_user_renders(self) -> None:
        """Gate 3: id-less pre-existing user nodes must never be re-matched."""
        token = "pb-turn-1"

        def idless_user(body_html: str, seen_token: str = "") -> str:
            attr = f' data-pb-seen="{seen_token}"' if seen_token else ""
            return (
                f'<div data-message-item="true" data-message-role="user"{attr}>'
                '<span data-message-accessibility-surrogate="true">You:</span>'
                f'<div class="msg-body">{body_html}</div>'
                "</div>"
            )

        args = _base_args(
            beforeUserIds=[],
            beforeCount=1,
            beforeLast="이전 턴 답변",
            turnText="계속",
            promptText="계속",
            userMode=True,
            turnToken=token,
        )
        before_body = "".join([
            idless_user("계속", token),
            _assistant_node("a1", "이전 턴 답변"),
        ])
        after_body = "".join([
            idless_user("계속", token),
            _assistant_node("a1", "이전 턴 답변"),
            idless_user("계속"),
            _assistant_node("a2", "이번 턴의 새 답변"),
        ])
        with tempfile.TemporaryDirectory(prefix="muse_idless_fixtures_") as tmp_str:
            tmp = Path(tmp_str)
            fixtures = []
            for name, body in (
                ("idless_before_new_user_renders", before_body),
                ("idless_after_new_user_renders", after_body),
            ):
                file_path = tmp / f"{name}.html"
                file_path.write_text(_fixture_doc(body), encoding="utf-8")
                fixtures.append({"name": name, "file": str(file_path), "args": dict(args)})
            results = _run_turn_extract_fixtures(tmp, fixtures)

        # Before the new user node renders: no anchor and no stale previous reply.
        r = results["idless_before_new_user_renders"]
        self.assertIsNone(r["anchor_id"])
        self.assertEqual(r["candidate"], "")
        self.assertNotIn("이전 턴 답변", r["candidate"])

        # After the new ID-less user node + reply render: ONLY the new reply.
        r = results["idless_after_new_user_renders"]
        self.assertEqual(r["candidate"], "이번 턴의 새 답변")
        self.assertNotIn("이전 턴 답변", r["candidate"])


if __name__ == "__main__":
    unittest.main()
