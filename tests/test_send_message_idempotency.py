"""Integration tests for optional `idempotency_key` on `POST /send-message`.

Verifies the atomic SQLite idempotency contract backed by
`pairing_respond_idempotency`:
1. Exact retry returns HTTP 200 `{ ok: true, duplicate: true,
   idempotency_applied: true, message_id, to_id, to_alias, room_id }` with
   zero new DB rows.
2. Reusing an `idempotency_key` with altered `text`, `room_id`, `to_id`,
   `reply_to_id`, `attachments`, or `proactive` returns HTTP 409
   `idempotency_key_conflict` with zero new DB rows.
3. Legacy `pairing_respond_idempotency` rows with NULL `request_fingerprint`
   fail closed with HTTP 409 `idempotency_key_conflict`.
4. Invalid `idempotency_key` (empty, whitespace-only, >128 chars, non-string)
   returns HTTP 400 `invalid_idempotency_key`.
5. Omitting `idempotency_key` preserves 100% legacy `/send-message` behavior.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-send-msg-idem-token"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class SendMessageIdempotencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "peers.db"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        for key in (
            "CLAUDE_PEERS_PUBLIC_URL",
            "PEERS_PUBLIC_URL",
            "CLAUDE_PEERS_MCP_OAUTH",
            "CLAUDE_PEERS_STALE_TIMEOUT_MS",
            "CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC",
            "HUBBOT_PROVIDER",
            "HUBBOT_AUTH_TYPE",
            "HUBBOT_MODEL",
            "HUBBOT_BASE_URL",
            "HUBBOT_API_KEY",
            "HUBBOT_RUNTIME",
            "HUBBOT_RUST_URL",
            "HUBBOT_WATCHDOG_INTERVAL_MS",
            "HUBBOT_ROUTINE_INTERVAL_MS",
        ):
            env.pop(key, None)
        env.update(
            {
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_PORT": str(cls.port),
                "CLAUDE_PEERS_DB": str(cls.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "CLAUDE_PEERS_STALE_TIMEOUT_MS": "600000",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
            }
        )
        cls.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 20.0
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                err = cls.proc.stderr.read() if cls.proc.stderr else ""
                raise RuntimeError(f"broker exited early: {err}")
            try:
                with urllib.request.urlopen(f"{cls.base}/health", timeout=0.5) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.05)
        else:
            cls._kill_proc()
            raise RuntimeError("broker failed to start")

        st, body = cls.req("POST", "/api/peers", {"alias": "Idem-Human", "role": "human", "kind": "peer"})
        assert st in (200, 201), f"create human failed: {st} {body}"
        cls.human_id = body["id"]

        st, body = cls.req("POST", "/api/peers", {"alias": "Idem-Human-2", "role": "human", "kind": "peer"})
        assert st in (200, 201), f"create human 2 failed: {st} {body}"
        cls.human2_id = body["id"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls._kill_proc()
        cls.tmp.cleanup()

    @classmethod
    def _kill_proc(cls) -> None:
        if cls.proc.poll() is None:
            cls.proc.send_signal(subprocess.signal.SIGTERM)
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        if cls.proc.stderr:
            cls.proc.stderr.close()

    @classmethod
    def req(
        cls,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(f"{cls.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=15) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
            return exc.code, parsed

    def _db_count(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with sqlite3.connect(self.db_path, timeout=10) as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    def _db_exec(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        with sqlite3.connect(self.db_path, timeout=10) as conn:
            conn.execute(sql, params)
            conn.commit()

    def _register_bot(self, name: str) -> str:
        st, body = self.req(
            "POST",
            "/register",
            {
                "logical_name": name,
                "kind": "peer",
                "role": "bot",
                "pid": 0,
                "cwd": "/tmp",
            },
        )
        self.assertEqual(st, 200, body)
        self.assertTrue(body.get("send_idempotency"), body)
        return body["id"]

    def _human_send(self, to_id: str, text: str, room_id: str) -> int:
        st, body = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": to_id, "text": text, "room_id": room_id},
        )
        self.assertEqual(st, 201, body)
        return int(body["id"])

    def test_exact_retry_deduplicates_with_zero_new_rows(self) -> None:
        bot_id = self._register_bot("IdemExactBot")
        st_hb, hb = self.req("POST", "/heartbeat", {"id": bot_id})
        self.assertEqual(st_hb, 200, hb)
        self.assertTrue(hb.get("send_idempotency"), hb)

        room_id = f"direct:{bot_id}"
        parent_id = self._human_send(bot_id, "please answer once", room_id)
        key = f"grok:{bot_id}:r1:{secrets.token_hex(6)}"
        payload = {
            "from_id": bot_id,
            "to_id": self.human_id,
            "room_id": room_id,
            "reply_to_id": parent_id,
            "text": "exact idempotent reply",
            "idempotency_key": key,
        }

        st1, r1 = self.req("POST", "/send-message", payload)
        self.assertEqual(st1, 200, r1)
        self.assertTrue(r1["ok"])
        self.assertFalse(r1["duplicate"])
        self.assertTrue(r1["idempotency_applied"])
        self.assertIsInstance(r1["message_id"], int)
        self.assertEqual(r1["to_id"], self.human_id)
        self.assertEqual(r1["to_alias"], "Idem-Human")
        self.assertEqual(r1["room_id"], room_id)

        # Drain human inbox after first commit: exactly 1 message delivered.
        st_p1, p1 = self.req("POST", "/poll-messages", {"id": self.human_id})
        self.assertEqual(st_p1, 200, p1)
        self.assertEqual([m["id"] for m in p1.get("messages", []) if m.get("from_id") == bot_id], [r1["message_id"]])

        st2, r2 = self.req("POST", "/send-message", payload)
        self.assertEqual(st2, 200, r2)
        self.assertTrue(r2["ok"])
        self.assertTrue(r2["duplicate"])
        self.assertTrue(r2["idempotency_applied"])
        self.assertEqual(r2["message_id"], r1["message_id"])
        self.assertEqual(r2["to_id"], self.human_id)
        self.assertEqual(r2["to_alias"], "Idem-Human")
        self.assertEqual(r2["room_id"], room_id)

        # Duplicate replay must deliver 0 new messages to the recipient.
        st_p2, p2 = self.req("POST", "/poll-messages", {"id": self.human_id})
        self.assertEqual(st_p2, 200, p2)
        self.assertEqual([m["id"] for m in p2.get("messages", []) if m.get("from_id") == bot_id], [])

        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_id, "exact idempotent reply")),
            1,
        )
        self.assertEqual(
            self._db_count(
                "SELECT COUNT(*) FROM pairing_respond_idempotency WHERE peer_id = ? AND idempotency_key = ?",
                (bot_id, key),
            ),
            1,
        )

    def test_conflict_409_on_any_payload_mutation_and_legacy_null_fingerprint(self) -> None:
        bot_id = self._register_bot("IdemConflictBot")
        room_a = f"direct:{bot_id}"
        parent_1 = self._human_send(bot_id, "question 1", room_a)
        parent_2 = self._human_send(bot_id, "question 2", room_a)
        key = f"grok:{bot_id}:conflict:{secrets.token_hex(6)}"

        base_payload = {
            "from_id": bot_id,
            "to_id": self.human_id,
            "room_id": room_a,
            "reply_to_id": parent_1,
            "text": "original answer",
            "idempotency_key": key,
        }
        st1, r1 = self.req("POST", "/send-message", base_payload)
        self.assertEqual(st1, 200, r1)
        count_before = self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,))

        mutations = [
            ("text", {**base_payload, "text": "mutated answer"}),
            ("room_id", {**base_payload, "room_id": "grp:other-room"}),
            ("to_id", {**base_payload, "to_id": self.human2_id}),
            ("reply_to_id", {**base_payload, "reply_to_id": parent_2}),
            ("attachments", {**base_payload, "attachments": ["att-extra"]}),
            ("proactive", {**base_payload, "proactive": True}),
        ]
        for label, mutated in mutations:
            with self.subTest(mutation=label):
                st, body = self.req("POST", "/send-message", mutated)
                self.assertEqual(st, 409, f"{label}: {st} {body}")
                self.assertFalse(body.get("ok"))
                self.assertEqual(body.get("error"), "idempotency_key_conflict")
                self.assertEqual(
                    self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,)),
                    count_before,
                )

        # Missing legacy fingerprint (request_fingerprint IS NULL) fails closed with 409.
        legacy_key = f"grok:{bot_id}:legacy:{secrets.token_hex(6)}"
        self._db_exec(
            """INSERT INTO pairing_respond_idempotency
               (hub_id, peer_id, idempotency_key, message_id, room_id, reply_to_id, created_at, request_fingerprint)
               VALUES ('default', ?, ?, ?, ?, ?, datetime('now'), NULL)""",
            (bot_id, legacy_key, r1["message_id"], room_a, parent_1),
        )
        st_leg, body_leg = self.req("POST", "/send-message", {**base_payload, "idempotency_key": legacy_key})
        self.assertEqual(st_leg, 409, body_leg)
        self.assertEqual(body_leg.get("error"), "idempotency_key_conflict")
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,)),
            count_before,
        )

    def test_invalid_idempotency_key_returns_400(self) -> None:
        bot_id = self._register_bot("IdemInvalidKeyBot")
        count_before = self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,))
        for bad_key in ("", "   ", "\t\n", "k" * 129, 12345):
            with self.subTest(bad_key=repr(bad_key)):
                st, body = self.req(
                    "POST",
                    "/send-message",
                    {
                        "from_id": bot_id,
                        "to_id": self.human_id,
                        "text": "should be rejected",
                        "idempotency_key": bad_key,
                    },
                )
                self.assertEqual(st, 400, body)
                self.assertFalse(body.get("ok"))
                self.assertEqual(body.get("error"), "invalid_idempotency_key")
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,)),
            count_before,
        )

    def test_omitting_idempotency_key_preserves_legacy_behavior(self) -> None:
        bot_id = self._register_bot("IdemLegacyBot")
        payload = {
            "from_id": bot_id,
            "to_id": self.human_id,
            "text": "legacy repeated send",
        }
        st1, r1 = self.req("POST", "/send-message", payload)
        st2, r2 = self.req("POST", "/send-message", payload)
        self.assertEqual(st1, 200, r1)
        self.assertEqual(st2, 200, r2)
        self.assertTrue(r1["ok"])
        self.assertTrue(r2["ok"])
        self.assertNotIn("duplicate", r1)
        self.assertNotIn("idempotency_applied", r1)
        self.assertNotIn("duplicate", r2)
        self.assertNotIn("idempotency_applied", r2)
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_id, "legacy repeated send")),
            2,
        )


if __name__ == "__main__":
    unittest.main()
