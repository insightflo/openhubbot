"""`scripts/start-hub.ts`: the hub and HubBot start together without Docker."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-hub.ts"
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()

# Stands in for peers-hubbot: serves /health on HUBBOT_BIND_ADDR.
FAKE_HUBBOT = """#!/usr/bin/env bun
const [hostname, port] = process.env.HUBBOT_BIND_ADDR.split(":");
await Bun.write(process.env.HUBBOT_DB_PATH, JSON.stringify({
  broker: process.env.HUBBOT_BROKER_URL, vault: process.env.CLAUDE_PEERS_VAULT_ADMIN_KEY ?? null,
}));
Bun.serve({ hostname, port: Number(port), fetch: () => Response.json({ ok: true }) });
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _asset() -> str | None:
    system = platform.system().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
    name = f"peers-hubbot-{system}-{arch}"
    return name if name in {"peers-hubbot-linux-amd64", "peers-hubbot-linux-arm64", "peers-hubbot-darwin-arm64"} else None


class StartHubTests(unittest.TestCase):
    def setUp(self) -> None:
        if not _asset():
            self.skipTest("no published HubBot for this platform")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.release = Path(self.tmp.name) / "release"
        self.home.mkdir()
        self.release.mkdir()
        self.port = _free_port()
        self.proc: subprocess.Popen[str] | None = None
        self.addCleanup(self.stop)

    def publish(self, *, tamper: bool = False) -> None:
        asset = self.release / str(_asset())
        asset.write_text(FAKE_HUBBOT, encoding="utf-8")
        digest = hashlib.sha256(asset.read_bytes()).hexdigest()
        (self.release / "peers-hubbot-checksums.txt").write_text(f"{digest}  {asset.name}\n", encoding="utf-8")
        if tamper:
            asset.write_text(FAKE_HUBBOT + "// changed\n", encoding="utf-8")
        release = str(self.release)

        class Handler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=release, **kwargs)

            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.release_url = f"http://127.0.0.1:{server.server_address[1]}"

    def env(self, **extra: str) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not re.match(r"(CLAUDE_)?PEERS_|HUBBOT_", k)}
        env.update(HOME=str(self.home), LANG="C.UTF-8", TZ="UTC", CLAUDE_PEERS_PORT=str(self.port), PEERS_HUBBOT_PROBE_MS="300")
        env.pop("LC_ALL", None)
        if hasattr(self, "release_url"):
            env["PEERS_RELEASE_BASE_URL"] = self.release_url
        env.update(extra)
        return env

    def start(self, *args: str, **extra: str) -> str:
        self.output = Path(self.tmp.name) / "out.txt"
        with self.output.open("w") as out:
            self.proc = subprocess.Popen(
                ["bun", str(SCRIPT), *args], cwd=self.home, env=self.env(**extra), stdout=out, stderr=out, text=True,
            )
        deadline = time.time() + 30
        while time.time() < deadline:
            text = self.output.read_text(encoding="utf-8")
            if "Your hub is running" in text:
                return text
            if self.proc.poll() is not None:
                break
            time.sleep(0.1)
        self.fail(f"hub did not start: {self.output.read_text(encoding='utf-8')}")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(timeout=15)

    def get(self, path: str, token: str = "") -> dict:
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def wait_runtime(self, healthy: bool, token: str = "") -> dict:
        deadline = time.time() + 15
        while time.time() < deadline:
            runtime = self.get("/api/hubbot/runtime", token)
            online = self.get("/api/snapshot", token)["hubbot"]["online"]
            if runtime["rust_healthy"] is healthy and online is healthy:
                return runtime
            time.sleep(0.2)
        self.fail(f"HubBot never became healthy={healthy}")

    def test_first_start_fetches_verified_hubbot_and_stops_both(self) -> None:
        self.publish()
        text = self.start(CLAUDE_PEERS_VAULT_ADMIN_KEY="keep-in-hub")
        self.assertIn(f"http://127.0.0.1:{self.port}/dashboard", text)
        runtime = self.wait_runtime(True)
        cached = self.home / ".peers-bridge" / "bin" / f"peers-hubbot-{VERSION}"
        self.assertTrue(cached.exists())
        seen = json.loads((self.home / ".peers-bridge" / "hub" / "hubbot-rust.db").read_text(encoding="utf-8"))
        self.assertEqual(seen, {"broker": f"http://127.0.0.1:{self.port}", "vault": None})
        self.stop()
        with self.assertRaises(urllib.error.URLError):
            urllib.request.urlopen(runtime["rust_url"] + "/health", timeout=2)

    def test_download_that_fails_its_checksum_is_never_run(self) -> None:
        self.publish(tamper=True)
        text = self.start()
        self.assertIn("did not match its published checksum", text)
        self.assertFalse((self.home / ".peers-bridge" / "bin").exists())
        self.wait_runtime(False)

    def test_token_goes_to_private_files_and_never_to_the_screen(self) -> None:
        text = self.start("--token", "--no-hubbot")
        server_env = self.home / ".peers-bridge" / "hub-server.env"
        client_env = self.home / ".peers-bridge" / "hub.env"
        token = server_env.read_text(encoding="utf-8").strip().partition("=")[2]
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.assertNotIn(token, text)
        self.assertIn(str(server_env), text)
        self.assertIn(token, client_env.read_text(encoding="utf-8"))
        for path in (server_env, client_env):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        with self.assertRaises(urllib.error.HTTPError) as denied:
            self.get("/api/snapshot")
        self.assertEqual(denied.exception.code, 401)
        self.assertEqual(self.get("/health", token)["status"], "ok")
        self.stop()
        # Same token next time, also without the flag.
        self.start("--no-hubbot")
        self.assertEqual(server_env.read_text(encoding="utf-8").strip().partition("=")[2], token)
        self.assertEqual(self.get("/health", token)["status"], "ok")

    def test_existing_client_env_is_left_alone(self) -> None:
        client_env = self.home / ".peers-bridge" / "hub.env"
        client_env.parent.mkdir()
        client_env.write_text("CLAUDE_PEERS_BROKER_AUTH=Bearer other-hub\n", encoding="utf-8")
        self.start("--token", "--no-hubbot")
        self.assertEqual(client_env.read_text(encoding="utf-8"), "CLAUDE_PEERS_BROKER_AUTH=Bearer other-hub\n")

    def test_separately_run_hubbot_is_not_started_twice(self) -> None:
        self.publish()
        url = f"http://127.0.0.1:{_free_port()}"
        text = self.start(HUBBOT_RUST_URL=url)
        self.assertIn("using the one you run separately", text)
        self.assertEqual(self.get("/api/hubbot/runtime")["rust_url"], url)
        self.assertFalse((self.home / ".peers-bridge" / "bin").exists())

    def test_busy_port_is_explained_before_anything_starts(self) -> None:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", self.port))
            sock.listen()
            done = subprocess.run(["bun", str(SCRIPT), "--token"], env=self.env(), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"Port {self.port} is already in use", done.stderr)
        self.assertFalse((self.home / ".peers-bridge").exists(), "nothing is written before the port check")

    def test_programs_are_only_fetched_over_https(self) -> None:
        script = f"""import {{ isTrustedDownloadUrl as ok }} from {json.dumps(str(SCRIPT))};
        console.log(JSON.stringify(["https://github.com/x","http://127.0.0.1:1/x","http://localhost/x",
          "http://github.com/x","http://127.0.0.1.example.com/x","ftp://x","x"].map(ok)));"""
        done = subprocess.run(["bun", "-e", script], capture_output=True, text=True, timeout=20)
        self.assertEqual(json.loads(done.stdout), [True, True, True, False, False, False, False], done.stderr)

    def test_existing_database_is_kept(self) -> None:
        (self.home / ".claude-peers.db").write_bytes(b"")
        self.start("--no-hubbot")
        self.assertGreater((self.home / ".claude-peers.db").stat().st_size, 0)
        self.assertFalse((self.home / ".peers-bridge" / "hub" / "peers.db").exists())

    def test_failing_hubbot_is_not_reported_as_stopped(self) -> None:
        # It answers, only badly: "start HubBot" would be the wrong advice.
        class Failing(SimpleHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(503)
                self.end_headers()
                self.wfile.write(b'{"ok":false}')

            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Failing)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.start("--no-hubbot", HUBBOT_RUST_URL=f"http://127.0.0.1:{server.server_address[1]}")
        time.sleep(1.5)
        self.assertTrue(self.get("/api/snapshot")["hubbot"]["online"])
        server.shutdown()
        server.server_close()
        self.wait_runtime(False)

    def test_hubbot_that_is_off_says_so_with_the_way_to_start_it(self) -> None:
        self.start("--no-hubbot", HUBBOT_RUST_URL=f"http://127.0.0.1:{_free_port()}")
        self.wait_runtime(False)
        body = json.dumps({"to_id": "hubbot", "text": "안녕"}).encode()
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/messages", data=body, headers={"Content-Type": "application/json"},
        ), timeout=5).read()
        deadline = time.time() + 10
        while time.time() < deadline:
            texts = [m["text"] for m in self.get("/api/snapshot")["recent_messages"] if m["from_id"] == "hubbot"]
            if any("bun scripts/start-hub.ts" in t for t in texts):
                self.assertFalse(any("ECONNREFUSED" in t for t in texts))
                return
            time.sleep(0.2)
        self.fail("HubBot did not explain that it is off")


if __name__ == "__main__":
    unittest.main()
