"""HubBot AI-mode voice call gating and spoken-response prompt tests.

Covers the virtual HubBot target in ``POST /api/voice/call/token``: Stage-1
hubs must reject cleanly with HTTP 409, while AI-brain hubs get the same
turn/LiveKit token as any regular peer. Also verifies that ``voice_call: true``
injects the spoken-Korean, no-Markdown directive into the real Rust engine's
autonomous prompt without affecting plain text turns.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import test_hubbot_broker as hub_broker  # noqa: E402

# Voice-call directives as the REAL Rust engine renders them
# (services/hubbot-rust/crates/hubbot-rig/src/guidelines.rs build_system_prompt):
# spoken Korean first, a hard ban on structured chat affordances a voice call
# cannot render, no internal framework names, and long work delegated away.
SPOKEN_KO_DIRECTIVE = "지금은 음성 통화 중입니다. 핵심 답을 먼저 1~3문장의 자연스러운 한국어 구어체로만 말하세요."
SPOKEN_KO_STRUCTURE_BAN = (
    "음성 통화 중에는 ```hubbot-card JSON 코드블록, [선택지] 메뉴, 마크다운 표, 굵게, 제목, 코드펜스, "
    "```chart·```mermaid·```svg 시각 블록을 절대 사용하지 마세요."
)
SPOKEN_KO_NO_FRAMEWORK_NAMES = (
    "NeverStuck, pstack, MISTOLOGY, RRSI, Dreaming 같은 내부 스킬·프레임워크 이름도 말하지 말고"
)
SPOKEN_KO_DELEGATION = (
    "다단계 조사·여러 봇 조율처럼 오래 걸리는 일은 start_background_job에 맡긴 뒤 접수 사실만 짧게 말하세요."
)
# Chat-only line: present in plain text turns, never in voice prompts.
CHAT_TOOL_PREVIEW_GUIDANCE = "변경 도구는 반드시 실제 도구 호출로 실행하고, 확인이 필요한 경우 시스템이 자동으로 미리보기를 반환합니다."

# Force turn mode deterministically even if the developer shell exports LiveKit env.
VOICE_ENV_OVERRIDES = {
    "LIVEKIT_URL": "",
    "LIVEKIT_API_KEY": "",
    "LIVEKIT_API_SECRET": "",
}


def _executable(path: Path) -> Path | None:
    return path if path.is_file() and os.access(path, os.X_OK) else None


def _resolve_hubbot_bin() -> Path | None:
    """Same binary discovery contract as tests/test_hubbot_rust_e2e.py."""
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


HUBBOT_BIN = _resolve_hubbot_bin()


class HubBotRustSidecarMixin:
    """Spawn the real `peers-hubbot` sidecar and wire the broker to it.

    The broker's HubBot runtime is Rust-only since the 3A-2b cutover (the
    in-process TS engine was removed), so voice-call prompt assertions need a
    live sidecar reachable through `HUBBOT_RUST_URL` — the same spawn/cleanup
    contract as tests/test_hubbot_rust_e2e.py.
    """

    def setUp(self) -> None:
        if HUBBOT_BIN is None:
            raise unittest.SkipTest("peers-hubbot binary not built")
        self.rust_port = hub_broker._free_port()
        self.rust_base = f"http://127.0.0.1:{self.rust_port}"
        self.rust_process: subprocess.Popen | None = None
        # The broker resolves HUBBOT_RUST_URL from its process env at spawn
        # time, so the sidecar URL must ride env_overrides into super().setUp().
        self.env_overrides = {
            **self.env_overrides,
            "HUBBOT_RUST_URL": self.rust_base,
            "HUBBOT_RUST_TIMEOUT_MS": "15000",
        }
        super().setUp()
        # tearDown() is skipped when setUp() fails mid-way while doCleanups()
        # always runs, so the broker is reaped through addCleanup as well.
        self.addCleanup(self._stop_broker)
        self._start_rust_sidecar()

    def tearDown(self) -> None:
        self._stop_rust_sidecar()
        super().tearDown()

    def _start_rust_sidecar(self) -> None:
        rust_env = os.environ.copy()
        for key in list(rust_env):
            if key.startswith("HUBBOT_"):
                rust_env.pop(key, None)
        rust_env.update(
            {
                "HUBBOT_BIND_ADDR": f"127.0.0.1:{self.rust_port}",
                "HUBBOT_BROKER_URL": self.base,
                "CLAUDE_PEERS_HUB_TOKEN": hub_broker.TOKEN,
                "HUBBOT_DB_PATH": str(self.root / "hubbot-rust.db"),
                "HUBBOT_MAX_CONCURRENT_JOBS": "3",
                # Background routine ticks would race the prompt assertions.
                "HUBBOT_RUST_ROUTINE_INTERVAL_MS": "0",
            }
        )
        self.rust_process = subprocess.Popen(
            [str(HUBBOT_BIN)],
            cwd=REPO_ROOT,
            env=rust_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(self._stop_rust_sidecar)
        hub_broker._wait_for(self._rust_health_ok, timeout=15.0, description="peers-hubbot sidecar health")

    def _rust_health_ok(self) -> bool:
        try:
            with urllib.request.urlopen(f"{self.rust_base}/health", timeout=0.4) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
                return response.status == 200 and payload.get("ok") is True
        except Exception:
            return False

    def _stop_rust_sidecar(self) -> None:
        process = getattr(self, "rust_process", None)
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)


def _message_content_text(message: dict[str, Any]) -> str:
    """System message content as text — the Rust engine sends content parts."""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text") or "") for part in content if isinstance(part, dict)
        )
    return str(content or "")


def _openai_text(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class HubBotVoiceCallTests(HubBotRustSidecarMixin, hub_broker.HubBotBrokerTestCase):
    env_overrides = VOICE_ENV_OVERRIDES

    def test_stage1_voice_call_token_rejects_with_not_autonomous(self) -> None:
        status, payload = self.request(
            "POST",
            "/api/voice/call/token",
            {"peer_id": "hubbot"},
        )
        self.assertEqual(status, 409, payload)
        self.assertFalse(payload.get("ok", False))
        self.assertEqual(payload.get("error"), "hubbot_not_autonomous")
        self.assertIn("AI 두뇌", payload.get("message", ""))

        # Aliases and room-style addresses hit the same clean gate (never 404/500).
        for address in ("허브봇", "hub_bot", "direct:hubbot"):
            with self.subTest(peer_id=address):
                status, payload = self.request(
                    "POST",
                    "/api/voice/call/token",
                    {"peer_id": address},
                )
                self.assertEqual(status, 409, payload)
                self.assertEqual(payload.get("error"), "hubbot_not_autonomous")

    def test_autonomous_voice_call_token_returns_direct_hubbot_room(self) -> None:
        status, configured = self.put_config(
            {
                "provider": "zai",
                "auth_type": "api_key",
                "api_key": "sk-test-hubbot-voice-call-123456",
            }
        )
        self.assertEqual(status, 200, configured)
        self.assertEqual(configured["config"]["mode"], "autonomous")

        status, payload = self.request(
            "POST",
            "/api/voice/call/token",
            {"peer_id": "hubbot"},
        )
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        self.assertEqual(payload.get("peer_id"), "hubbot")
        self.assertEqual(payload.get("peer_label"), "허브봇")
        self.assertEqual(payload.get("chat_room_id"), "direct:hubbot")
        # LiveKit unconfigured in this test env -> graceful turn mode, never 404/500.
        self.assertEqual(payload.get("mode"), "turn")
        self.assertIn("call_mode", payload)
        self.assertIn("voice_id", payload)

    def test_voice_call_flag_injects_spoken_korean_prompt_only_when_true(self) -> None:
        human = self.create_peer("Owner", "human")
        mock = self.start_mock(
            "openai",
            responses=[
                _openai_text("네, 바로 확인하겠습니다."),
                _openai_text("봇 현황을 확인했습니다."),
            ],
        )
        status, configured = self.put_config(
            {
                "provider": "openai-compat",
                "base_url": f"{mock.base_url}/v1",
                "model": "mock-model",
                "api_key": "sk-local-voice-call-test-123456",
                "confirm_before_action": False,
            }
        )
        self.assertEqual(status, 200, configured)
        self.assertEqual(configured["config"]["mode"], "autonomous")

        status, sent = self.request(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": "hubbot",
                "room_id": "direct:hubbot",
                "text": "지금 음성으로 짧게 알려줘",
                "voice_call": True,
            },
        )
        self.assertEqual(status, 201, sent)
        self.wait_hub_reply(int(sent["id"]))

        status, sent_plain = self.request(
            "POST",
            "/api/messages",
            {
                "from_id": human,
                "to_id": "hubbot",
                "room_id": "direct:hubbot",
                "text": "봇 현황 보여줘",
            },
        )
        self.assertEqual(status, 201, sent_plain)
        self.wait_hub_reply(int(sent_plain["id"]))

        self.assertEqual(len(mock.requests), 2)
        voice_system = _message_content_text(mock.requests[0]["body"]["messages"][0])
        plain_system = _message_content_text(mock.requests[1]["body"]["messages"][0])
        self.assertEqual(mock.requests[0]["body"]["messages"][0].get("role"), "system")
        self.assertEqual(mock.requests[1]["body"]["messages"][0].get("role"), "system")
        # Voice-call turns carry the Rust engine's spoken prompt: natural spoken
        # Korean, no ```hubbot-card / [선택지] / Markdown / framework names.
        self.assertIn(SPOKEN_KO_DIRECTIVE, voice_system)
        self.assertIn(SPOKEN_KO_STRUCTURE_BAN, voice_system)
        self.assertIn(SPOKEN_KO_NO_FRAMEWORK_NAMES, voice_system)
        self.assertIn(SPOKEN_KO_DELEGATION, voice_system)
        self.assertNotIn(CHAT_TOOL_PREVIEW_GUIDANCE, voice_system)

        # Plain turns get the opposite: no spoken-call directive, execution-
        # oriented chat guidance kept.
        self.assertNotIn(SPOKEN_KO_DIRECTIVE, plain_system)
        self.assertNotIn(SPOKEN_KO_STRUCTURE_BAN, plain_system)
        self.assertNotIn(SPOKEN_KO_NO_FRAMEWORK_NAMES, plain_system)
        self.assertNotIn(SPOKEN_KO_DELEGATION, plain_system)
        self.assertIn(CHAT_TOOL_PREVIEW_GUIDANCE, plain_system)
        self.assertIn("허브봇", plain_system)

        # The voice marker is internal only: it never adds a key to the snapshot contract.
        hubbot_snapshot = self.snapshot()["hubbot"]
        self.assertNotIn("voice_call", hubbot_snapshot)
        self.assertNotIn("hubBotVoiceCallUntil", hubbot_snapshot)


if __name__ == "__main__":
    unittest.main()
