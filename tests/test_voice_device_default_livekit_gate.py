"""Voice device-default STT/TTS + LiveKit call gate (T1 broker + web).

Contract under test (client-agnostic HTTP SSOT):

  * ``GET /api/voice/config`` on a fresh hub reports the keyless defaults
    ``stt_default_engine: "device"`` and ``tts_default_provider: "device"``
    plus ``livekit_enabled: false`` and ``call_enabled: false``, so Web and
    Mobile both fall back to built-in speech without any API key.
  * ``POST /api/voice/call/token`` never silently starts a broken call when
    LiveKit is not configured: the response keeps the pinned ``mode: "turn"``
    (existing tests) and carries ``call_enabled: false`` plus
    ``livekit_enabled: false`` so clients gate cleanly.
  * Explicit cloud provider configuration (OpenAI / Groq / Deepgram /
    ElevenLabs / LiveKit) stays honored for backward compatibility.
  * Static build checks confirm the web dashboard implements the same gate:
    the ``#ktmCallBtn`` is disabled while LiveKit is unconfigured,
    ``startVoiceCall`` returns before touching turn-mode fallback, and the
    voice settings dialog labels ``device`` as the keyless default.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BROKER_PATH = ROOT / "broker.remote-hub.ts"
BUILD_SCRIPT = ROOT / "scripts" / "build_dashboard.mjs"
DASHBOARD_HTML = ROOT / "dashboard.html"
VOICE_JS = ROOT / "web" / "dashboard" / "js" / "50-pwa-voice-livekit.js"
ROOM_CONTROLS_JS = ROOT / "web" / "dashboard" / "js" / "32-messenger-room-controls.js"
TELEPHONY_JS = ROOT / "web" / "dashboard" / "js" / "55-telephony-sms.js"
DIALOGS_HTML = ROOT / "web" / "dashboard" / "markup" / "10-dialogs-core.html"

TOKEN = "voice-device-gate-token"

# Every env var that could silently arm a cloud STT/TTS provider on the test
# broker; clearing them all guarantees a truly fresh hub.
CLEAR_VOICE_ENV = (
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "LIVEKIT_STT_AGENT_NAME",
    "LIVEKIT_STT_MODEL",
    "LIVEKIT_STT_LANGUAGE",
    "DEEPGRAM_API_KEY",
    "ELEVENLABS_API_KEY",
    "ELEVEN_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_STT_API_KEY",
    "OPENAI_TTS_API_KEY",
    "GROQ_API_KEY",
    "GROQ_STT_API_KEY",
    "GOOGLE_TTS_API_KEY",
    "PEERS_STT_PROVIDER",
    "PEERS_STT_MODEL",
    "PEERS_STT_BASE_URL",
    "PEERS_TTS_PROVIDER",
    "PEERS_TTS_MODEL",
    "PEERS_TTS_VOICE",
    "PEERS_TTS_BASE_URL",
    "PEERS_CALL_MODE",
    "PEERS_REALTIME_MODEL",
    "PEERS_REALTIME_VOICE",
    "PEERS_CALL_AUTO_SUMMARY",
    "PEERS_CALL_AUTO_TASK",
    "PEERS_CALL_SAVE_TRANSCRIPT",
    "PEERS_CALL_TASK_MODE",
    "CLAUDE_PEERS_VOICE_ENV_FILE",
)

MAX_MODULE_LINES = 2500

GATE_NOTICE_KO = "LiveKit이 설정되지 않아 통화가 비활성화되어 있습니다. 음성 설정에서 LiveKit을 연결해 주세요."
CALL_BTN_GATE_KO = "LiveKit 미설정 (음성 설정에서 LiveKit을 연결하면 통화가 활성화됩니다)"
DEVICE_LABEL_KO = "디바이스 내장 (기본 · 키 불필요)"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _runtime() -> str | None:
    return shutil.which("bun") or shutil.which("node")


class _BrokerFixture:
    def __init__(self, tmp_dir: Path, extra_env: dict[str, str] | None = None) -> None:
        self.tmp_dir = tmp_dir
        port = _free_port()
        self.base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        for key in CLEAR_VOICE_ENV:
            env.pop(key, None)
            env[key] = ""
        if extra_env:
            env.update(extra_env)
        env.update(
            {
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_PORT": str(port),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_DB": str(tmp_dir / "peers.db"),
            }
        )
        self.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("broker failed to start")

    def req(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {TOKEN}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode())

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)


class VoiceDeviceDefaultBrokerTests(unittest.TestCase):
    def test_fresh_hub_config_defaults_to_device_and_call_disabled(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            fx = _BrokerFixture(Path(tmp))
            try:
                status, cfg = fx.req("GET", "/api/voice/config")
                self.assertEqual(status, 200)
                self.assertFalse(cfg["livekit_enabled"])
                self.assertFalse(cfg["call_enabled"])
                self.assertEqual(cfg["call_enabled"], cfg["livekit_enabled"])
                self.assertEqual(cfg["stt_default_engine"], "device")
                self.assertEqual(cfg["tts_default_provider"], "device")
                self.assertEqual(cfg["provider"], "device")
                self.assertEqual(cfg["tts_provider"], "device")
                self.assertFalse(cfg["direct_stt_enabled"])
                self.assertFalse(cfg["tts_enabled"])
                self.assertEqual(cfg["source"], "none")
            finally:
                fx.stop()

    def test_fresh_hub_call_token_reports_disabled_not_broken_call(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            fx = _BrokerFixture(Path(tmp))
            try:
                st_peer, peer = fx.req("POST", "/api/peers", {"alias": "GateBot", "role": "peer", "summary": "gate"})
                self.assertIn(st_peer, (200, 201))

                st_tok, tok = fx.req("POST", "/api/voice/call/token", {"peer_id": peer["id"]})
                self.assertEqual(st_tok, 200)
                # mode "turn" is pinned by existing voice tests; the gate fields
                # are what clients must key on.
                self.assertEqual(tok["mode"], "turn")
                self.assertFalse(tok["call_enabled"])
                self.assertFalse(tok["livekit_enabled"])
                self.assertTrue(tok["ok"])
            finally:
                fx.stop()

    def test_livekit_env_enables_call_and_tts_stays_device(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            fx = _BrokerFixture(
                Path(tmp),
                {
                    "LIVEKIT_URL": "wss://device-gate.livekit.cloud",
                    "LIVEKIT_API_KEY": "APIdevgate123",
                    "LIVEKIT_API_SECRET": "device-gate-secret-456",
                },
            )
            try:
                status, cfg = fx.req("GET", "/api/voice/config")
                self.assertEqual(status, 200)
                self.assertTrue(cfg["livekit_enabled"])
                self.assertTrue(cfg["call_enabled"])
                self.assertEqual(cfg["call_enabled"], cfg["livekit_enabled"])
                # LiveKit counts as configured STT; TTS stays keyless device.
                self.assertEqual(cfg["stt_default_engine"], "livekit")
                self.assertEqual(cfg["tts_default_provider"], "device")
            finally:
                fx.stop()

    def test_explicit_cloud_providers_preserved_and_device_selectable(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            fx = _BrokerFixture(Path(tmp))
            try:
                st_put, saved = fx.req(
                    "PUT",
                    "/api/voice/config",
                    {"provider": "deepgram", "direct_api_key": "dg_device_gate_key"},
                )
                self.assertEqual(st_put, 200)
                self.assertTrue(saved["ok"])
                self.assertEqual(saved["provider"], "deepgram")
                self.assertEqual(saved["stt_default_engine"], "deepgram")
                self.assertTrue(saved["direct_stt_enabled"])

                st_cfg, cfg = fx.req("GET", "/api/voice/config")
                self.assertEqual(st_cfg, 200)
                self.assertEqual(cfg["stt_default_engine"], "deepgram")
                self.assertFalse(cfg["call_enabled"])

                # Switching back to the keyless device engine must be accepted.
                st_dev, dev = fx.req("PUT", "/api/voice/config", {"provider": "device"})
                self.assertEqual(st_dev, 200)
                self.assertEqual(dev["provider"], "device")
                self.assertEqual(dev["stt_default_engine"], "device")

                st_bad, _ = fx.req("PUT", "/api/voice/config", {"provider": "not-a-provider"})
                self.assertEqual(st_bad, 400)
            finally:
                fx.stop()


class VoiceDeviceDefaultWebStaticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.voice_js = VOICE_JS.read_text(encoding="utf-8")
        cls.room_js = ROOM_CONTROLS_JS.read_text(encoding="utf-8")
        cls.telephony_js = TELEPHONY_JS.read_text(encoding="utf-8")
        cls.dialogs_html = DIALOGS_HTML.read_text(encoding="utf-8")
        cls.dashboard = DASHBOARD_HTML.read_text(encoding="utf-8")

    def test_device_labeled_as_keyless_default_for_stt_and_tts(self) -> None:
        # STT and TTS selects both carry the keyless device option.
        self.assertIn('<option value="device">' + DEVICE_LABEL_KO + "</option>", self.dialogs_html)
        stt_block = self.dialogs_html.index('id="voiceProviderSelect"')
        tts_block = self.dialogs_html.index('id="voiceTtsProviderSelect"')
        self.assertIn(DEVICE_LABEL_KO, self.dialogs_html[stt_block:tts_block])
        self.assertIn(DEVICE_LABEL_KO, self.dialogs_html[tts_block:])
        # The built dashboard carries the same labels.
        self.assertGreaterEqual(self.dashboard.count(DEVICE_LABEL_KO), 2)

    def test_effective_voice_engine_defaults_to_device(self) -> None:
        # The server-side "device" provider pins the client engine to device
        # before any cloud/livekit branch can claim it.
        engine_block = self.voice_js[self.voice_js.index("function effectiveVoiceEngine()") :]
        engine_block = engine_block[: engine_block.index("\n}")]
        self.assertIn("voiceEnginePref === 'device'", engine_block)
        self.assertIn("voiceServerCfg.provider === 'device'", engine_block)
        self.assertLess(
            engine_block.index("voiceServerCfg.provider === 'device'"),
            engine_block.index("voiceServerCfg.direct_stt_enabled"),
        )
        # The pre-config default mirrors the broker SSOT.
        self.assertIn("provider: 'device'", self.voice_js)
        self.assertIn("tts_provider: 'device'", self.voice_js)

    def test_call_button_disabled_while_livekit_unconfigured(self) -> None:
        sync_block = self.room_js[self.room_js.index("function syncMessengerHeaderActions(") :]
        sync_block = sync_block[: sync_block.index("\nfunction renderMessengerRoomBanners")]
        self.assertIn("ktmCallBtn.hidden = !showCall", sync_block)
        self.assertIn("voiceServerCfg.livekit_enabled", sync_block)
        self.assertIn("ktmCallBtn.disabled = !livekitReady", sync_block)
        self.assertIn("aria-disabled", sync_block)
        self.assertIn(CALL_BTN_GATE_KO, sync_block)
        # The built dashboard carries the same gate.
        self.assertIn("ktmCallBtn.disabled = !livekitReady", self.dashboard)
        self.assertIn(CALL_BTN_GATE_KO, self.dashboard)

    def test_call_button_state_refreshes_after_config_load_or_save(self) -> None:
        # loadVoiceConfig already re-renders; the save and reset handlers must
        # also refresh the call button gate after voiceServerCfg changes.
        save_block = self.voice_js[self.voice_js.index("$('voiceSettingsForm')") :]
        save_block = save_block[: save_block.index("$('voiceSettingsTestBtn')")]
        self.assertIn("renderMessengerIfOpen()", save_block)
        clear_block = self.voice_js[self.voice_js.index("$('voiceSettingsClearBtn')") :][:1800]
        self.assertIn("renderMessengerIfOpen()", clear_block)
        load_block = self.voice_js[self.voice_js.index("async function loadVoiceConfig()") :]
        load_block = load_block[: load_block.index("\n}")]
        self.assertIn("renderMessengerIfOpen()", load_block)

    def test_start_voice_call_gated_before_turn_fallback(self) -> None:
        start = self.telephony_js.index("async function startVoiceCall(peer) {")
        gate = self.telephony_js.index("voiceServerCfg.livekit_enabled", start)
        state_flip = self.telephony_js.index("voiceCallState.active = true;", start)
        # The gate must fire before the call state machine starts, so an
        # unconfigured hub never enters turn-mode fallback.
        self.assertLess(gate, state_flip)
        self.assertIn(GATE_NOTICE_KO, self.telephony_js)
        # The token response gate (stale client config) also ends the call
        # instead of silently falling back to turn mode.
        self.assertIn("tok.call_enabled === false", self.telephony_js)
        self.assertIn(GATE_NOTICE_KO, self.dashboard)

    def test_device_stt_selected_by_default_when_unconfigured(self) -> None:
        dlg_block = self.voice_js[self.voice_js.index("async function openVoiceSettingsDialog()") :]
        dlg_block = dlg_block[: dlg_block.index("syncVoiceProviderFields(false)")]
        self.assertIn("cloudConfigured ? (voiceServerCfg.direct_provider || 'deepgram') : 'device'", dlg_block)
        # Saving the device selection sends a device payload without keys.
        payload_block = self.voice_js[self.voice_js.index("function buildVoiceSettingsPayload()") :]
        payload_block = payload_block[: payload_block.index("voiceSettingsForm")]
        self.assertIn("provider === 'device'", payload_block)

    def test_no_new_em_dashes_or_innerhtml_in_gate_strings(self) -> None:
        for label in (GATE_NOTICE_KO, CALL_BTN_GATE_KO, DEVICE_LABEL_KO):
            self.assertNotIn("\u2014", label)
        for name, src in (
            ("voice_js", self.voice_js),
            ("room_js", self.room_js),
            ("telephony_js", self.telephony_js),
        ):
            with self.subTest(module=name):
                self.assertNotIn("innerHTML", src)
                self.assertNotIn("insertAdjacentHTML", src)

    def test_touched_js_modules_stay_under_line_cap(self) -> None:
        for path in (VOICE_JS, ROOM_CONTROLS_JS, TELEPHONY_JS):
            with self.subTest(module=path.name):
                line_count = len(path.read_text(encoding="utf-8").splitlines())
                self.assertLessEqual(line_count, MAX_MODULE_LINES)

    def test_dashboard_build_check_green(self) -> None:
        runtime = _runtime()
        if runtime is None:
            raise unittest.SkipTest("bun or node is required for the dashboard build check")
        result = subprocess.run(
            [runtime, str(BUILD_SCRIPT), "--check"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("OK: dashboard.html is up to date", result.stdout)


if __name__ == "__main__":
    unittest.main()
