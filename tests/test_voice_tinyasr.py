"""TinyASR as a speech service: the hub runs it itself, without a key."""

import gzip
import hashlib
import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from .test_voice_stt import _req, _start_broker, _transcribe_raw, _wav_bytes

ROOT = Path(__file__).resolve().parent.parent
SIZES = {"ko.tzf": 42_241_406, "en-ru-uk.tzf": 38_257_705, "silero_vad.onnx": 2_204_103, "tinylid.bin": 4_443_098}

# Stands in for peers-tinyasr: checks what the hub hands over, answers like it.
FAKE = r"""#!/usr/bin/env python3
import json, os, sys, time
args = sys.argv[1:]
if args[0] == "check":
    print(json.dumps({"ok": True, "languages": ["ko"], "tinyasr": 9})); sys.exit()
wav = sys.stdin.buffer.read()
lang = args[args.index("--lang") + 1]
here = os.path.dirname(os.path.abspath(__file__))
json.dump({"args": args, "env": sorted(os.environ), "riff": wav[:4].decode("latin1"),
           "rate": int.from_bytes(wav[24:28], "little")}, open(os.path.join(here, "seen.json"), "w"))
if os.path.exists(os.path.join(here, "broken")):
    print(json.dumps({"ok": False, "error": "ko.tzf: bad file"})); sys.exit(1)
print(json.dumps({"ok": True, "text": " 회의는 세 시예요. ", "language": lang, "audio_ms": 200, "took_ms": 5}))
"""


def _fake_program(tmp_path: Path) -> Path:
    program = tmp_path / "bin" / "peers-tinyasr"
    program.parent.mkdir(exist_ok=True)
    program.write_text(FAKE.replace("/usr/bin/env python3", sys.executable, 1), encoding="utf-8")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return program


def _models(tmp_path: Path, *names: str) -> Path:
    folder = tmp_path / "models"
    folder.mkdir(exist_ok=True)
    for name in names:
        with open(folder / name, "wb") as f:
            f.truncate(SIZES[name])  # sparse: the hub checks the size, the fake program reads nothing
    return folder


@pytest.fixture
def hub(tmp_path: Path):
    program = _fake_program(tmp_path)
    env = {
        "PEERS_TINYASR_BIN": str(program),
        "PEERS_TINYASR_MODEL_DIR": str(_models(tmp_path, "ko.tzf", "silero_vad.onnx")),
        "HUB_SECRET_FOR_TEST": "do-not-pass-on",
        "ELEVENLABS_API_KEY": "",
        "ELEVEN_API_KEY": "",
    }
    proc, base, token = _start_broker(tmp_path, env)
    yield base, token, program.parent
    proc.terminate()
    proc.wait(timeout=5)


def test_transcribes_on_the_hub_without_a_key(hub):
    base, token, folder = hub
    st, before = _req(base, token, "GET", "/api/voice/config")
    assert (st, before["provider"], before["tinyasr"]["state"]) == (200, "device", "ready")

    st, saved = _req(base, token, "PUT", "/api/voice/config", {"provider": "tinyasr", "language": "ko"})
    assert st == 200
    assert (saved["provider"], saved["direct_provider"], saved["direct_model"]) == ("tinyasr", "tinyasr", "tinyasr")
    assert saved["direct_stt_enabled"] is True
    assert saved["direct_api_key_set"] is False

    st, tested = _req(base, token, "POST", "/api/voice/test", {"provider": "tinyasr"})
    assert (st, tested["ok"]) == (200, True), tested

    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available")
    st, heard = _transcribe_raw(base, token, _wav_bytes(), "audio/wav", "?language=ko-KR")
    assert st == 200, heard
    assert (heard["text"], heard["provider"], heard["language"]) == ("회의는 세 시예요.", "tinyasr", "ko")
    seen = json.loads((folder / "seen.json").read_text())
    assert (seen["riff"], seen["rate"]) == ("RIFF", 16000)
    assert seen["args"][seen["args"].index("--lang") + 1] == "ko"
    assert "HUB_SECRET_FOR_TEST" not in seen["env"]
    assert "CLAUDE_PEERS_HUB_TOKEN" not in seen["env"]


def test_says_why_when_it_cannot_transcribe(hub):
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available")
    base, token, folder = hub
    _req(base, token, "PUT", "/api/voice/config", {"provider": "tinyasr", "language": "ko"})
    st, body = _transcribe_raw(base, token, _wav_bytes(), "audio/wav", "?language=ja")
    assert (st, body["error"]) == (400, "unsupported_language")
    st, body = _transcribe_raw(base, token, b"\x00" * 256, "audio/mp4", "?language=ko")
    assert (st, body["error"]) == (400, "unsupported_audio_format")
    (folder / "broken").touch()
    st, body = _transcribe_raw(base, token, _wav_bytes(), "audio/wav", "?language=ko")
    assert (st, body["error"]) == (502, "stt_local_error")
    assert "bad file" in body["message"]


def test_switching_keeps_the_cloud_key_for_playback_calls_and_the_way_back(hub):
    base, token, _ = hub
    _req(base, token, "PUT", "/api/voice/config",
         {"provider": "elevenlabs", "direct_api_key": "sk_eleven_kept_1", "tts_provider": "elevenlabs"})
    st, cfg = _req(base, token, "PUT", "/api/voice/config", {"provider": "tinyasr"})
    assert st == 200
    assert cfg["provider"] == "tinyasr"
    assert (cfg["tts_enabled"], cfg["tts_reusing_stt_key"]) == (True, True)
    assert cfg["direct_api_key_set"] is False

    # Saving again with TinyASR keeps it too, and so does a stop at the device's own recognizer.
    _req(base, token, "PUT", "/api/voice/config",
         {"provider": "tinyasr", "direct_api_key": "typed-by-mistake", "direct_model": "tinyasr"})
    st, back = _req(base, token, "PUT", "/api/voice/config", {"provider": "elevenlabs"})
    assert (back["provider"], back["direct_api_key_hint"]) == ("elevenlabs", "sk_e…t_1")
    assert back["direct_model"] == "scribe_v2"
    _req(base, token, "PUT", "/api/voice/config", {"provider": "device"})
    st, cfg = _req(base, token, "PUT", "/api/voice/config", {"provider": "tinyasr"})
    assert (cfg["provider"], cfg["tts_enabled"]) == ("tinyasr", True)

    # Another service must not be handed ElevenLabs' key.
    st, other = _req(base, token, "PUT", "/api/voice/config", {"provider": "deepgram", "tts_provider": "device"})
    assert other["direct_api_key_set"] is False


def test_refuses_the_choice_when_the_program_is_missing(tmp_path: Path):
    proc, base, token = _start_broker(tmp_path, {"PEERS_TINYASR_BIN": str(tmp_path / "nowhere")})
    try:
        st, cfg = _req(base, token, "GET", "/api/voice/config")
        assert cfg["tinyasr"]["state"] == "no_program"
        st, body = _req(base, token, "PUT", "/api/voice/config", {"provider": "tinyasr"})
        assert st == 400
        assert "cargo build" in json.dumps(body, ensure_ascii=False)
        st, cfg = _req(base, token, "GET", "/api/voice/config")
        assert cfg["provider"] == "device"
    finally:
        proc.terminate()
        proc.wait(timeout=5)


DOWNLOAD = """
import { createTinyAsr } from "%s/broker/tinyasr.ts";
const [dataDir, baseUrl, good, bad, size, gzSize, program] = process.argv.slice(1);
const file = (gzSha256) => ({ name: "ko.tzf", bytes: Number(size), gzBytes: Number(gzSize), gzSha256 });
const out = [];
for (const sha of [bad, good]) {
  const asr = createTinyAsr({ dataDir, baseUrl, env: { PEERS_TINYASR_BIN: program, PATH: process.env.PATH }, models: { ko: [file(sha)] } });
  out.push(asr.status("ko").state);
  const twice = [asr.install("ko"), asr.install("ko")];
  out.push(asr.status("ko").state);
  await Promise.all(twice);
  out.push(asr.status("ko").state);
}
console.log(JSON.stringify(out));
"""


def test_download_is_checked_before_use(tmp_path: Path):
    model = os.urandom(300_000)
    packed = gzip.compress(model)
    asked: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(packed)))
            self.end_headers()
            self.wfile.write(packed)

        def log_message(self, *_args):
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = subprocess.run(
            ["bun", "-e", DOWNLOAD % ROOT, str(tmp_path), f"http://127.0.0.1:{server.server_port}",
             hashlib.sha256(packed).hexdigest(), "0" * 64, str(len(model)), str(len(packed)), str(_fake_program(tmp_path))],
            capture_output=True, text=True, timeout=30,
        )
    finally:
        server.shutdown()
        server.server_close()
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == ["missing", "downloading", "failed", "missing", "downloading", "ready"]
    assert asked == ["/ko.tzf.gz", "/ko.tzf.gz"]
    folder = next(p for p in tmp_path.iterdir() if p.name.startswith("tinyasr-"))
    assert [p.name for p in folder.iterdir()] == ["ko.tzf"]
    assert (folder / "ko.tzf").read_bytes() == model
