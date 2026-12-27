"""A restarted temporary bot returns as itself (broker/peer_resume.ts)."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Hub(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.db = self.home / "hub.db"
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.hub: subprocess.Popen[bytes] | None = None
        self.addCleanup(self.stop_hub)
        self.start_hub()

    def env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not re.match(r"(CLAUDE_)?PEERS_|HUBBOT_|HERDR_|HC_|OPENBOT_", k)}
        env.update(HOME=str(self.home), CLAUDE_PEERS_PORT=str(self.port), CLAUDE_PEERS_DB=str(self.db))
        return env

    def start_hub(self) -> None:
        self.hub = subprocess.Popen(
            ["bun", str(ROOT / "broker.remote-hub.ts")], cwd=ROOT, env=self.env(),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        self.wait(lambda: self.call("GET", "/health")[0] == 200, "hub start")

    def stop_hub(self) -> None:
        if self.hub and self.hub.poll() is None:
            self.hub.terminate()
            self.hub.wait(timeout=15)

    def call(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.url + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                self.headers = response.headers
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")
        except (urllib.error.URLError, ConnectionError):
            return 0, {}

    def wait(self, check, what: str, timeout: float = 20):
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = check()
            if result:
                return result
            time.sleep(0.1)
        self.fail(f"timed out: {what}")

    def peers(self) -> dict[str, dict]:
        return {p["id"]: p for p in self.call("GET", "/api/snapshot")[1]["peers"]}


class ResumeKeyTests(Hub):
    def register(self, name: str, **extra) -> dict:
        body = {"logical_name": name, "pid": 0, "cwd": "/work", "summary": "", "kind": "peer", "bridge_mode": "cloud", **extra}
        status, payload = self.call("POST", "/register", body)
        self.assertEqual(status, 200, payload)
        return payload

    def ticket(self, first: dict) -> dict:
        return {"resumable": True, "resume_peer_id": first["id"], "resume_key": first["resume_key"]}

    def test_stopped_bot_returns_with_its_id_and_room(self) -> None:
        first = self.register("scout", resumable=True)
        self.assertEqual(self.headers["Cache-Control"], "no-store")
        room = f"direct:{first['id']}"
        self.call("POST", "/send-message", {"from_id": first["id"], "to_id": first["id"], "text": "keep me", "room_id": room})
        self.call("POST", "/unregister", {"id": first["id"], "bridge_mode": "cloud"})
        self.assertNotIn(first["id"], self.peers())
        self.stop_hub()
        self.start_hub()
        again = self.register("scout", **self.ticket(first))
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(again["alias"], "scout")
        self.assertNotIn("resume_key", again, "a working key is not replaced")
        self.assertEqual(self.peers()[first["id"]]["status"], "online")

    def test_same_name_without_the_key_is_a_different_bot(self) -> None:
        first = self.register("scout", resumable=True)
        self.call("POST", "/unregister", {"id": first["id"]})
        other_key = self.register("other", resumable=True)["resume_key"]
        for claim in ({}, {"peer_id": first["id"]}, {"resume_peer_id": first["id"]},
                      {"resume_peer_id": first["id"], "resume_key": "ohb_rk_" + "A" * 43},
                      {"resume_peer_id": first["id"], "resume_key": other_key}):
            with self.subTest(claim=sorted(claim)):
                impostor = self.register("scout", resumable=True, **claim)
                self.assertNotEqual(impostor["id"], first["id"])
                self.assertIn("resume_key", impostor)
                self.call("POST", "/unregister", {"id": impostor["id"]})

    def test_running_bot_cannot_be_taken_over_by_id_or_name(self) -> None:
        first = self.register("scout", resumable=True)
        status, _ = self.call("POST", "/register", {
            "logical_name": "scout", "pid": 0, "cwd": "/x", "summary": "", "peer_id": first["id"], "resume_peer_id": first["id"],
        })
        self.assertEqual(status, 409)
        self.assertEqual(self.peers()[first["id"]]["cwd"], "/work")

    def test_name_taken_meanwhile_keeps_both_bots_apart(self) -> None:
        first = self.register("scout", resumable=True)
        self.call("POST", "/unregister", {"id": first["id"]})
        newcomer = self.register("scout")
        again = self.register("scout", **self.ticket(first))
        self.assertEqual((again["id"], again["alias"]), (first["id"], None))
        self.assertEqual(self.peers()[newcomer["id"]]["alias"], "scout")

    def test_name_and_settings_given_in_the_dashboard_survive(self) -> None:
        first = self.register("scout", resumable=True)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE peers SET alias='정찰', alias_key='정찰', alias_custom=1, voice_id='v1', notify_muted=1 WHERE id=?", (first["id"],))
        self.call("POST", "/unregister", {"id": first["id"]})
        again = self.register("scout", **self.ticket(first))
        self.assertEqual(again["alias"], "정찰")
        with sqlite3.connect(self.db) as db:
            row = db.execute("SELECT alias_custom, voice_id, notify_muted, managed FROM peers WHERE id=?", (first["id"],)).fetchone()
        self.assertEqual(row, (1, "v1", 1, 0))

    def test_lost_dashboard_name_is_no_longer_marked_as_chosen(self) -> None:
        first = self.register("scout", resumable=True)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE peers SET alias='정찰', alias_key='정찰', alias_custom=1 WHERE id=?", (first["id"],))
        self.call("POST", "/unregister", {"id": first["id"]})
        self.register("정찰")
        self.assertEqual(self.register("scout", **self.ticket(first))["alias"], "scout")
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT alias_custom FROM peers WHERE id=?", (first["id"],)).fetchone(), (0,))

    def test_managed_bot_ignores_the_key(self) -> None:
        first = self.register("scout", resumable=True)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE peers SET managed=1 WHERE id=?", (first["id"],))
        self.register("scout", **self.ticket(first))
        self.assertEqual(self.peers()[first["id"]]["managed"], 1)

    def test_deleted_bot_does_not_come_back(self) -> None:
        first = self.register("scout", resumable=True)
        self.assertEqual(self.call("DELETE", f"/api/peers/{first['id']}?force=1")[0], 200)
        self.stop_hub()  # forgets the in-memory list of revoked ids
        self.start_hub()
        self.assertNotEqual(self.register("scout", **self.ticket(first))["id"], first["id"])

    def test_only_a_hash_is_stored_and_only_for_those_who_ask(self) -> None:
        first = self.register("scout", resumable=True)
        self.assertNotIn("resume_key", self.register("plain"))
        self.assertNotIn("resume_key", self.register("host", kind="openbot-host", agents=[], resumable=True))
        self.assertNotIn(first["resume_key"], json.dumps(self.call("GET", "/api/snapshot")[1]))
        self.stop_hub()
        raw = b"".join(p.read_bytes() for p in self.home.glob("hub.db*"))
        self.assertNotIn(first["resume_key"].encode(), raw)


@unittest.skipUnless(shutil.which("go"), "go not installed")
class RestartedClientTests(Hub):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bin_dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.bin_dir.cleanup)
        cls.peers_bin = Path(cls.bin_dir.name) / "peers"
        subprocess.run(["go", "build", "-o", str(cls.peers_bin), "./cmd/peers"], cwd=ROOT, check=True, timeout=300)

    def connect(self, name: str) -> tuple[subprocess.Popen[bytes], str]:
        env = self.env()
        env["PATH"] = f"{self.fake_cli()}:{env['PATH']}"
        proc = subprocess.Popen(
            [str(self.peers_bin), "--broker-url", self.url, "--name", name, "connect", "--cli", "claude"],
            cwd=self.home, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )
        self.addCleanup(lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGKILL))
        peer = self.wait(lambda: next((p["id"] for p in self.peers().values()
                                       if p["alias"] == name and p["pid"] == proc.pid), None), f"{name} online")
        return proc, peer

    def fake_cli(self) -> Path:
        path = self.home / "fakebin"
        path.mkdir(exist_ok=True)
        cli = path / "claude"
        cli.write_text("#!/bin/sh\nexit 0\n")
        cli.chmod(0o755)
        return path

    def test_stop_and_kill_both_come_back_as_the_same_bot(self) -> None:
        proc, first = self.connect("scout")
        state = next(self.home.glob(".peers-bridge/client/*/state.json"))
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o600)
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=20)
        self.wait(lambda: first not in self.peers(), "bot removed after a normal stop")
        proc, second = self.connect("scout")
        self.assertEqual(second, first)
        proc.kill()  # the hub still holds the row and maybe the stream
        proc.wait(timeout=10)
        _, third = self.connect("scout")
        self.assertEqual(third, first)
        _, other = self.connect("ranger")
        self.assertNotEqual(other, first)


if __name__ == "__main__":
    unittest.main()
