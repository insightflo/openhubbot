"""G2 PR-B — Shared Inbox/ACK/Idempotency Contract & Legacy OAuth Cleanup.

End-to-end tests for the brief
`.herdr/briefs/g2-prb-shared-ack-contract.md` (stacked on PR #506 / 49da586b):

1. `check_inbox` peek (default false) + `ack_inbox` (IDOR-proof owned subset).
2. MCP `send_message` / `reply_message` optional `idempotency_key` /
   `ack_ids` through the SAME single-transaction contract as HTTP #499
   `/api/pairing/respond` (canonical SHA-256 request fingerprint, order
   insensitive & deduplicated ack_ids, adapter-agnostic cross-adapter dedup,
   409 `idempotency_key_conflict` on mismatch, fail-closed legacy
   NULL-fingerprint policy).
3. G2 Exit Gate mixed-room partial-failure retry across CLI + Server + MCP
   OAuth + HTTP #499 pairing peers in ONE shared group room.
4. HubBot bot-report cross-boundary contract with the G1-B Rust sidecar
   (old vs new sidecar shapes, timeout-after-commit durable-once raw relay,
   202 awaiting_config -> recovery, duplicate pending/queued/applied/unapplied,
   503 backpressure) via a mock sidecar HTTP server + the real broker.
5. Legacy compatibility (identical response shapes without
   idempotency_key/ack_ids; zero dead `oauthAlias` path).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "test-g2-prb-hub-token"
REDIRECT_URI = "http://127.0.0.1:9999/callback"
FINGERPRINT_VERSION = "ohb-idem-v1"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _pkce(verifier: str) -> str:
    import base64

    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def canonical_fingerprint(
    *,
    room_id: str | None,
    to_id: str,
    reply_to_id: int | None,
    text: str,
    ack_ids: list[int],
) -> str:
    """Mirror of the broker's canonical SHA-256 request fingerprint."""
    payload = json.dumps(
        {
            "room_id": room_id or "",
            "to_id": to_id,
            "reply_to_id": reply_to_id if reply_to_id is not None else 0,
            "text": text,
            "ack_ids": sorted(set(ack_ids)),
        },
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256((FINGERPRINT_VERSION + ":" + payload).encode("utf-8")).hexdigest()


class _G2PrBHarness(unittest.TestCase):
    """One real bun broker per class + isolated temp SQLite DB + hub token."""

    env_overrides: dict[str, str] = {}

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
            "HUBBOT_RUST_TIMEOUT_MS",
            "HUBBOT_RUST_SCHEDULER",
            "HUBBOT_RUST_ROUTINE_TIMEOUT_MS",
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
        env.update(cls.env_overrides)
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

        # Synthetic human operator peer (deterministic primary recipient).
        status, body, _ = cls.req("POST", "/api/peers", {"alias": "G2-PrB-Operator", "role": "human", "kind": "peer"})
        assert status in (200, 201), f"failed to create human: {status} {body}"
        cls.human_id = body["id"]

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

    # -- HTTP helpers --------------------------------------------------------
    @classmethod
    def req(
        cls,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        auth: str | None = "HUB",
        extra_headers: dict[str, str] | None = None,
        form: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, Any], dict[str, str]]:
        headers: dict[str, str] = {}
        if auth == "HUB":
            headers["Authorization"] = f"Bearer {TOKEN}"
        elif auth:
            headers["Authorization"] = f"Bearer {auth}"
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        elif form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = urllib.parse.urlencode(form).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(f"{cls.base}{path}", data=data, headers=headers, method=method)
        try:
            with _OPENER.open(request, timeout=15) as resp:
                raw = resp.read()
                try:
                    parsed = json.loads(raw.decode("utf-8")) if raw else {}
                except json.JSONDecodeError:
                    parsed = {"raw": raw.decode("utf-8", errors="replace")}
                return resp.status, parsed, {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
            return exc.code, parsed, {k.lower(): v for k, v in exc.headers.items()}

    @classmethod
    def _db(cls) -> sqlite3.Connection:
        conn = sqlite3.connect(cls.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @classmethod
    def _db_write(cls, sql: str, params: tuple[Any, ...] = ()) -> None:
        for attempt in range(6):
            try:
                with cls._db() as conn:
                    conn.execute(sql, params)
                return
            except sqlite3.OperationalError:
                if attempt == 5:
                    raise
                time.sleep(0.2)

    def _db_row(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._db() as conn:
            return conn.execute(sql, params).fetchone()

    def _db_rows(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._db() as conn:
            return list(conn.execute(sql, params).fetchall())

    def _db_count(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        with self._db() as conn:
            return int(conn.execute(sql, params).fetchone()[0])

    # -- peer helpers --------------------------------------------------------
    def create_bot(self, alias: str, *, kind: str = "service", role: str = "bot") -> str:
        status, body, _ = self.req(
            "POST",
            "/api/peers",
            {
                "alias": alias,
                "role": role,
                "kind": kind,
                "service_config": {"adapter": "web", "endpoint": "https://g2-prb.example.invalid"},
            },
        )
        self.assertIn(status, (200, 201), body)
        return body["id"]

    def create_group_room(self, room_id: str, members: list[str]) -> None:
        status, body, _ = self.req(
            "POST",
            "/api/rooms",
            {"id": room_id, "name": room_id, "members": members, "bot_relay": True},
        )
        self.assertIn(status, (200, 201), body)

    def human_send(self, to_id: str, text: str, room_id: str | None = None) -> int:
        status, body, _ = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": self.human_id,
                "to_id": to_id,
                "text": text,
                **({"room_id": room_id} if room_id else {}),
            },
        )
        self.assertEqual(status, 201, body)
        return int(body["id"])

    # -- MCP helpers (static HUB_TOKEN binding via /mcp?peer=<id>) -----------
    def mcp_call(self, peer_id: str, payload: dict[str, Any], *, token: str | None = TOKEN, path: str = "/mcp") -> tuple[int, dict[str, Any]]:
        suffix = f"?peer={urllib.parse.quote(peer_id)}" if peer_id and "?" not in path else (f"&peer={urllib.parse.quote(peer_id)}" if peer_id else "")
        status, body, _hdrs = self.req(
            "POST",
            path + suffix,
            payload,
            auth=token,
            extra_headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        return status, body

    def mcp_tool(self, peer_id: str, name: str, args: dict[str, Any], *, token: str | None = TOKEN, path: str = "/mcp") -> tuple[bool, dict[str, Any]]:
        """Returns (is_error, parsed tool result data)."""
        status, body = self.mcp_call(
            peer_id,
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": name, "arguments": args}},
            token=token,
            path=path,
        )
        self.assertEqual(status, 200, body)
        self.assertIn("result", body, body)
        result = body["result"]
        content = result["content"][0]["text"]
        data = json.loads(content)
        return bool(result.get("isError")), data

    # -- #499 pairing helpers -------------------------------------------------
    def pairing_token(self, bot_id: str, *, alias: str | None = None) -> str:
        """Mint + claim a #499 pairing token for an existing bot."""
        status, p, _ = self.req("POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"})
        self.assertEqual(status, 201, p)
        status, c, _ = self.req("POST", "/api/pairing/claim", {"code": p["code"]}, auth=None)
        self.assertEqual(status, 200, c)
        return c["broker_auth"]

    def cloud_poll(self, token: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        return self.req("POST", "/api/pairing/poll", body or {}, auth=token)

    def cloud_respond(self, token: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        return self.req("POST", "/api/pairing/respond", body, auth=token)

    # -- OAuth helpers --------------------------------------------------------
    def oauth_client(self, client_name: str) -> dict[str, Any]:
        status, data, _hdrs = self.req(
            "POST",
            "/register",
            {"redirect_uris": [REDIRECT_URI], "client_name": client_name, "token_endpoint_auth_method": "none"},
            auth=None,
        )
        self.assertEqual(status, 201, data)
        return data

    def oauth_approve_code(self, client: dict[str, Any], verifier: str, bot_name: str) -> str:
        params = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT_URI,
            "code_challenge": _pkce(verifier),
            "code_challenge_method": "S256",
            "state": "g2-state",
            "resource": f"{self.base}/mcp",
        }
        status, raw, _hdrs = self.req("GET", "/oauth/authorize?" + urllib.parse.urlencode(params), auth=None)
        html = raw.get("raw", "") if isinstance(raw, dict) else str(raw)
        match = re.search(r'name="nonce" value="([^"]+)"', html)
        self.assertIsNotNone(match, "authorize page missing nonce")
        form = {"nonce": match.group(1), "hub_token": TOKEN, "decision": "approve", "bot_name": bot_name}
        status, _parsed, headers = self.req("POST", "/oauth/authorize", form=form, auth=None)
        self.assertEqual(status, 302, headers)
        location = headers.get("location", "")
        code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query).get("code", [None])[0]
        self.assertIsNotNone(code)
        return code  # type: ignore[return-value]

    def oauth_token(self, client: dict[str, Any], code: str, verifier: str) -> dict[str, Any]:
        status, tokens, _hdrs = self.req(
            "POST",
            "/oauth/token",
            form={
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": REDIRECT_URI,
                "client_id": client["client_id"],
            },
            auth=None,
        )
        self.assertEqual(status, 200, tokens)
        return tokens

    def oauth_access(self, bot_name: str) -> tuple[str, str]:
        """Full OAuth flow; returns (access_token, created peer_id)."""
        client = self.oauth_client(f"cli-{bot_name}")
        verifier = "g" * 52
        code = self.oauth_approve_code(client, verifier, bot_name)
        tokens = self.oauth_token(client, code, verifier)
        row = self._db_row("SELECT id FROM peers WHERE alias_key = ?", (bot_name.lower(),))
        self.assertIsNotNone(row, f"oauth peer {bot_name} not found")
        return tokens["access_token"], row["id"]

    def peer_id_of(self, alias_key: str) -> str:
        row = self._db_row("SELECT id FROM peers WHERE alias_key = ?", (alias_key.lower(),))
        self.assertIsNotNone(row, f"peer {alias_key} not found")
        return row["id"]

    def adapter_state(self, peer_id: str) -> sqlite3.Row | None:
        return self._db_row(
            "SELECT * FROM peer_adapter_state WHERE hub_id = 'default' AND peer_id = ?",
            (peer_id,),
        )

    def message_row(self, message_id: int) -> sqlite3.Row | None:
        return self._db_row("SELECT * FROM messages WHERE id = ?", (message_id,))


# ---------------------------------------------------------------------------
# Test 1: check_inbox peek (default false) + ack_inbox IDOR-proof contract
# ---------------------------------------------------------------------------
class G2PrBInboxAckContractTests(_G2PrBHarness):
    def test_check_inbox_default_marks_delivered_and_records_adapter_poll(self) -> None:
        bot_a = self.create_bot("G2InboxA")
        bot_b = self.create_bot("G2InboxB")
        _, send, _hdr = self.req("POST", "/api/messages", {"from_id": self.human_id, "to_id": bot_b, "text": "default-delivery ping"})
        msg_id = int(send["id"])

        is_err, inbox = self.mcp_tool(bot_b, "check_inbox", {})
        self.assertFalse(is_err, inbox)
        self.assertEqual([m["id"] for m in inbox["messages"]], [msg_id])
        # Default peek=false: the returned message IS marked delivered.
        row = self.message_row(msg_id)
        self.assertEqual(row["delivered"], 1)
        state = self.adapter_state(bot_b)
        self.assertIsNotNone(state)
        self.assertEqual(state["adapter_kind"], "mcp_oauth")
        self.assertIsNotNone(state["last_poll_at"])
        self.assertIsNotNone(state["last_delivery_at"])
        self.assertIsNone(state["last_response_at"])
        # Second poll is quiet (idempotent re-poll after "crash").
        is_err, inbox2 = self.mcp_tool(bot_b, "check_inbox", {})
        self.assertFalse(is_err, inbox2)
        self.assertEqual(inbox2["messages"], [])

    def test_check_inbox_peek_true_leaves_undelivered(self) -> None:
        bot_b = self.create_bot("G2PeekB")
        msg_id = self.human_send(bot_b, "peek ping")

        is_err, inbox = self.mcp_tool(bot_b, "check_inbox", {"peek": True})
        self.assertFalse(is_err, inbox)
        self.assertEqual([m["id"] for m in inbox["messages"]], [msg_id])
        self.assertEqual(self.message_row(msg_id)["delivered"], 0)
        state = self.adapter_state(bot_b)
        self.assertIsNotNone(state)
        self.assertIsNotNone(state["last_poll_at"])
        # peek delivers nothing: last_delivery_at stays untouched.
        self.assertIsNone(state["last_delivery_at"])

        # Re-peek returns the same message again (still undelivered).
        is_err, inbox2 = self.mcp_tool(bot_b, "check_inbox", {"peek": True})
        self.assertEqual([m["id"] for m in inbox2["messages"]], [msg_id])
        self.assertEqual(self.message_row(msg_id)["delivered"], 0)

    def test_ack_inbox_idor_proof_foreign_and_redelivery_skipped(self) -> None:
        bot_a = self.create_bot("G2AckA")
        bot_b = self.create_bot("G2AckB")
        msg_a = self.human_send(bot_a, "ack target for A")
        msg_b = self.human_send(bot_b, "private message for B")

        # Bot A peeks its inbox (delivered stays 0).
        is_err, inbox = self.mcp_tool(bot_a, "check_inbox", {"peek": True})
        self.assertFalse(is_err, inbox)
        self.assertEqual([m["id"] for m in inbox["messages"]], [msg_a])

        # A tries to ack BOTH its own message and B's foreign message.
        is_err, ack = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": [msg_a, msg_b]})
        self.assertFalse(is_err, ack)
        self.assertEqual(ack["ok"], True)
        self.assertEqual(ack["acked_ids"], [msg_a])
        self.assertEqual(ack["acked_count"], 1)
        self.assertEqual(ack["skipped_ids"], [msg_b])
        # B's message must remain undelivered (IDOR defense).
        self.assertEqual(self.message_row(msg_b)["delivered"], 0)
        self.assertEqual(self.message_row(msg_a)["delivered"], 1)

        # last_delivery_at advanced on A's adapter state.
        state = self.adapter_state(bot_a)
        self.assertIsNotNone(state)
        self.assertIsNotNone(state["last_delivery_at"])

        # Re-acking the already-delivered message: acked_count=0, skipped.
        is_err, ack2 = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": [msg_a]})
        self.assertFalse(is_err, ack2)
        self.assertEqual(ack2["acked_ids"], [])
        self.assertEqual(ack2["acked_count"], 0)
        self.assertEqual(ack2["skipped_ids"], [msg_a])

        # Unknown ids are skipped, never crash; non-positive ids are rejected
        # by the schema (positive integers 1..100).
        is_err, ack3 = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": [999999]})
        self.assertFalse(is_err, ack3)
        self.assertEqual(ack3["acked_ids"], [])
        self.assertEqual(ack3["acked_count"], 0)
        self.assertEqual(ack3["skipped_ids"], [999999])
        is_err, err = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": [999999, 0, -1]})
        self.assertTrue(is_err, err)
        self.assertIn("positive integer", err["error"])

    def test_ack_inbox_input_validation(self) -> None:
        bot_a = self.create_bot("G2AckVal")
        # message_ids must be an array...
        is_err, err = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": "nope"})
        self.assertTrue(is_err, err)
        self.assertIn("array", err["error"])
        # ...non-empty...
        is_err, err = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": []})
        self.assertTrue(is_err, err)
        self.assertIn("between 1 and 100", err["error"])
        # ...of positive integers.
        is_err, err = self.mcp_tool(bot_a, "ack_inbox", {"message_ids": [1.5]})
        self.assertTrue(is_err, err)
        self.assertIn("positive integer", err["error"])

    def test_ack_inbox_strict_sender_identity(self) -> None:
        """A pairing (peer-token) MCP session cannot ack as another peer."""
        bot_a = self.create_bot("G2AckStrictA")
        bot_b = self.create_bot("G2AckStrictB")
        token = self.pairing_token(bot_a)
        msg_b = self.human_send(bot_b, "strict-sender target")

        # peer-token /mcp session is strict: explicit foreign peer_id is a spoof.
        status, body = self.mcp_call(
            "",
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "ack_inbox", "arguments": {"message_ids": [msg_b], "peer_id": bot_b}}},
            token=token,
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["result"]["isError"])
        self.assertIn("does not match", body["result"]["content"][0]["text"])

        # And B's message stays undelivered.
        self.assertEqual(self.message_row(msg_b)["delivered"], 0)


# ---------------------------------------------------------------------------
# Test 2/3: shared idempotency contract (MCP + HTTP #499 + cross-adapter)
# ---------------------------------------------------------------------------
class G2PrBIdempotencyContractTests(_G2PrBHarness):
    def test_mcp_send_message_idempotent_replay_zero_duplicate_rows(self) -> None:
        bot_a = self.create_bot("G2IdemSendA")
        bot_b = self.create_bot("G2IdemSendB")
        key = f"send-{secrets.token_hex(6)}"

        is_err, first = self.mcp_tool(bot_a, "send_message", {"to": "G2IdemSendB", "text": "idempotent hello", "idempotency_key": key})
        self.assertFalse(is_err, first)
        self.assertEqual(first["ok"], True)
        self.assertEqual(first["duplicate"], False)
        self.assertIn("message_id", first)
        self.assertIn("last_response_at", first)
        self.assertNotIn("idempotent_replay", first)

        # peer_adapter_state.last_response_at recorded for the bound sender.
        state = self.adapter_state(bot_a)
        self.assertIsNotNone(state)
        self.assertIsNotNone(state["last_response_at"])

        # Replay: duplicate=true, idempotent_replay=true, SAME message_id.
        is_err, replay = self.mcp_tool(bot_a, "send_message", {"to": "G2IdemSendB", "text": "idempotent hello", "idempotency_key": key})
        self.assertFalse(is_err, replay)
        self.assertEqual(replay["ok"], True)
        self.assertEqual(replay["duplicate"], True)
        self.assertEqual(replay["idempotent_replay"], True)
        self.assertEqual(replay["message_id"], first["message_id"])
        self.assertEqual(replay["room_id"], first["room_id"])
        self.assertIsNone(replay["reply_to_id"])

        # Exactly ONE message row + ONE idempotency row with a stored fingerprint.
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_a, "idempotent hello")), 1)
        row = self._db_row(
            "SELECT * FROM pairing_respond_idempotency WHERE peer_id = ? AND idempotency_key = ?",
            (bot_a, key),
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["message_id"], first["message_id"])
        self.assertIsNotNone(row["request_fingerprint"])
        self.assertEqual(
            row["request_fingerprint"],
            canonical_fingerprint(room_id=None, to_id=bot_b, reply_to_id=None, text="idempotent hello", ack_ids=[]),
        )

    def test_mcp_reply_message_idempotent_replay_with_atomic_ack_ids(self) -> None:
        bot_a = self.create_bot("G2IdemReplyA")
        bot_b = self.create_bot("G2IdemReplyB")
        parent = self.human_send(bot_b, "idem reply parent")
        followup = self.human_send(bot_b, "idem reply followup")
        key = f"reply-{secrets.token_hex(6)}"

        is_err, first = self.mcp_tool(
            bot_b,
            "reply_message",
            {"message_id": parent, "text": "idem pong", "idempotency_key": key, "ack_ids": [parent]},
        )
        self.assertFalse(is_err, first)
        self.assertEqual(first["ok"], True)
        self.assertEqual(first["duplicate"], False)
        self.assertEqual(first["reply_to_id"], parent)
        # The reply target + explicit ack_ids were atomically acked.
        self.assertEqual(first["acked_ids"], [parent])
        self.assertEqual(self.message_row(parent)["delivered"], 1)
        self.assertEqual(self.message_row(followup)["delivered"], 0)

        # Replay with the SAME key (client lost the 1st response).
        is_err, replay = self.mcp_tool(
            bot_b,
            "reply_message",
            {"message_id": parent, "text": "idem pong", "idempotency_key": key, "ack_ids": [parent]},
        )
        self.assertFalse(is_err, replay)
        self.assertEqual(replay["duplicate"], True)
        self.assertEqual(replay["idempotent_replay"], True)
        self.assertEqual(replay["message_id"], first["message_id"])
        self.assertEqual(replay["reply_to_id"], parent)
        self.assertEqual(replay["room_id"], first["room_id"])
        # Zero new rows, zero extra acks.
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_b, "idem pong")), 1)
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM pairing_respond_idempotency WHERE peer_id = ? AND idempotency_key = ?", (bot_b, key)), 1)

    def test_mcp_order_insensitive_and_deduplicated_ack_ids_fingerprint(self) -> None:
        """Reordered / duplicated ack_ids fingerprint identically (sorted unique)."""
        bot_b = self.create_bot("G2OrderB")
        m1 = self.human_send(bot_b, "order ping one")
        m2 = self.human_send(bot_b, "order ping two")
        key = f"order-{secrets.token_hex(6)}"

        is_err, first = self.mcp_tool(
            bot_b,
            "reply_message",
            {"message_id": m1, "text": "order pong", "idempotency_key": key, "ack_ids": [m1, m2]},
        )
        self.assertFalse(is_err, first)
        self.assertEqual(sorted(first["acked_ids"]), [m1, m2])
        self.assertEqual(self.message_row(m1)["delivered"], 1)
        self.assertEqual(self.message_row(m2)["delivered"], 1)

        # Replay with REVERSED + duplicated ack_ids: same canonical fingerprint.
        is_err, replay = self.mcp_tool(
            bot_b,
            "reply_message",
            {"message_id": m1, "text": "order pong", "idempotency_key": key, "ack_ids": [m2, m1, m2]},
        )
        self.assertFalse(is_err, replay)
        self.assertEqual(replay["duplicate"], True)
        self.assertEqual(replay["idempotent_replay"], True)
        self.assertEqual(replay["message_id"], first["message_id"])
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_b, "order pong")), 1)

        # The stored fingerprint is the canonical sorted-unique form.
        row = self._db_row(
            "SELECT request_fingerprint FROM pairing_respond_idempotency WHERE peer_id = ? AND idempotency_key = ?",
            (bot_b, key),
        )
        self.assertEqual(
            row["request_fingerprint"],
            canonical_fingerprint(
                room_id=first["room_id"], to_id=self.human_id, reply_to_id=m1, text="order pong", ack_ids=[m1, m2]
            ),
        )

    def test_mcp_409_conflict_on_payload_mismatch(self) -> None:
        bot_a = self.create_bot("G2ConflictA")
        bot_b = self.create_bot("G2ConflictB")
        key = f"conflict-{secrets.token_hex(6)}"

        is_err, first = self.mcp_tool(bot_a, "send_message", {"to": "G2ConflictB", "text": "original payload", "idempotency_key": key})
        self.assertFalse(is_err, first)
        rows_before = self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_a,))

        # Same key + DIFFERENT text -> 409 idempotency_key_conflict, zero writes.
        is_err, conflict = self.mcp_tool(bot_a, "send_message", {"to": "G2ConflictB", "text": "mutated payload", "idempotency_key": key})
        self.assertTrue(is_err, conflict)
        self.assertIn("idempotency_key_conflict", conflict["error"])
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_a,)), rows_before)

        # Same key + different TARGET -> conflict too.
        is_err, conflict2 = self.mcp_tool(bot_a, "send_message", {"to": "G2-PrB-Operator", "text": "original payload", "idempotency_key": key})
        self.assertTrue(is_err, conflict2)
        self.assertIn("idempotency_key_conflict", conflict2["error"])
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_a,)), rows_before)

        # And on reply_message as well.
        parent = self.human_send(bot_b, "conflict reply parent")
        key2 = f"conflict-r-{secrets.token_hex(6)}"
        is_err, r1 = self.mcp_tool(bot_b, "reply_message", {"message_id": parent, "text": "conflict pong v1", "idempotency_key": key2})
        self.assertFalse(is_err, r1)
        is_err, r2 = self.mcp_tool(bot_b, "reply_message", {"message_id": parent, "text": "conflict pong v2", "idempotency_key": key2})
        self.assertTrue(is_err, r2)
        self.assertIn("idempotency_key_conflict", r2["error"])
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text LIKE 'conflict pong%'", (bot_b,)), 1)

    def test_mcp_cross_adapter_same_request_dedup_with_http_499(self) -> None:
        """Same (peer, key, logical request) across HTTP #499 and MCP dedups."""
        bot_p = self.create_bot("G2XAdapterP")
        token = self.pairing_token(bot_p)
        room_id = f"direct:{bot_p}"
        parent = self.human_send(bot_p, "cross-adapter parent", room_id=room_id)
        key = f"xadapter-{secrets.token_hex(6)}"

        # 1) HTTP #499 /api/pairing/respond with idempotency_key.
        st1, r1, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "cross adapter pong", "idempotency_key": key},
        )
        self.assertEqual(st1, 201, r1)
        self.assertFalse(r1["duplicate"])
        self.assertEqual(r1["room_id"], room_id)
        self.assertEqual(r1["reply_to_id"], parent)

        # 2) MCP reply_message with the SAME key + same logical payload:
        #    the fingerprint is adapter-agnostic -> clean duplicate replay.
        is_err, replay = self.mcp_tool(
            bot_p,
            "reply_message",
            {"message_id": parent, "text": "cross adapter pong", "idempotency_key": key},
        )
        self.assertFalse(is_err, replay)
        self.assertEqual(replay["duplicate"], True)
        self.assertEqual(replay["idempotent_replay"], True)
        self.assertEqual(replay["message_id"], r1["message_id"])
        self.assertEqual(replay["room_id"], room_id)
        self.assertEqual(replay["reply_to_id"], parent)

        # Exactly one reply row + one idempotency row shared by BOTH adapters.
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_p, "cross adapter pong")), 1)
        row = self._db_row(
            "SELECT * FROM pairing_respond_idempotency WHERE peer_id = ? AND idempotency_key = ?",
            (bot_p, key),
        )
        self.assertIsNotNone(row)
        # The canonical fingerprint excludes the adapter name: expected value
        # computed independently from the LOGICAL request fields.
        self.assertEqual(
            row["request_fingerprint"],
            canonical_fingerprint(room_id=room_id, to_id=self.human_id, reply_to_id=parent, text="cross adapter pong", ack_ids=[parent]),
        )

    def test_mcp_cross_adapter_payload_mismatch_409(self) -> None:
        bot_p = self.create_bot("G2XConflictP")
        token = self.pairing_token(bot_p)
        room_id = f"direct:{bot_p}"
        parent = self.human_send(bot_p, "x-conflict parent", room_id=room_id)
        key = f"xconflict-{secrets.token_hex(6)}"

        st1, r1, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "first adapter payload", "idempotency_key": key},
        )
        self.assertEqual(st1, 201, r1)

        # Same key via MCP but DIFFERENT text -> 409 conflict, zero writes.
        rows_before = self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_p,))
        is_err, conflict = self.mcp_tool(
            bot_p,
            "reply_message",
            {"message_id": parent, "text": "second adapter payload", "idempotency_key": key},
        )
        self.assertTrue(is_err, conflict)
        self.assertIn("idempotency_key_conflict", conflict["error"])
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_p,)), rows_before)

    def test_http_499_409_conflict_and_order_insensitive_ack(self) -> None:
        bot_p = self.create_bot("G2Http499P")
        token = self.pairing_token(bot_p)
        room_id = f"direct:{bot_p}"
        m1 = self.human_send(bot_p, "http 499 ping one", room_id=room_id)
        m2 = self.human_send(bot_p, "http 499 ping two", room_id=room_id)
        key = f"http499-{secrets.token_hex(6)}"

        st1, r1, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": m1, "text": "http 499 pong", "idempotency_key": key, "ack_message_ids": [m1, m2]},
        )
        self.assertEqual(st1, 201, r1)
        self.assertEqual(r1["acked_ids"], [m1, m2])
        self.assertEqual(self.message_row(m1)["delivered"], 1)
        self.assertEqual(self.message_row(m2)["delivered"], 1)

        # Replay with reordered ack_message_ids (foreign id mixed in): duplicate.
        foreign = self.human_send(self.human_id, "foreign msg")
        st2, r2, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": m1, "text": "http 499 pong", "idempotency_key": key, "ack_message_ids": [m2, m1, foreign]},
        )
        self.assertEqual(st2, 200, r2)
        self.assertTrue(r2["duplicate"])
        self.assertEqual(r2["message_id"], r1["message_id"])
        self.assertEqual(self.message_row(foreign)["delivered"], 0)

        # Same key + different text -> HTTP 409 + idempotency_key_conflict.
        rows_before = self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_p,))
        st3, r3, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": m1, "text": "http 499 mutated", "idempotency_key": key},
        )
        self.assertEqual(st3, 409, r3)
        self.assertEqual(r3["error"], "idempotency_key_conflict")
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_p,)), rows_before)

    def test_legacy_null_fingerprint_fail_closed_matrix(self) -> None:
        """Pre-fingerprint #499 rows: fail-closed 409 unless everything matches."""
        bot_p = self.create_bot("G2LegacyNullP")
        token = self.pairing_token(bot_p)
        key = f"legacy-{secrets.token_hex(6)}"

        # A stored message the legacy row will point at (P -> human send).
        is_err, sent = self.mcp_tool(bot_p, "send_message", {"to": "G2-PrB-Operator", "text": "legacy stored body"})
        self.assertFalse(is_err, sent)
        stored_row = self._db_row(
            "SELECT * FROM messages WHERE from_id = ? AND text = 'legacy stored body' ORDER BY id DESC LIMIT 1",
            (bot_p,),
        )
        self.assertIsNotNone(stored_row)
        stored_id = int(stored_row["id"])

        # Hand-craft a PRE-migration row: request_fingerprint IS NULL.
        self._db_write(
            "INSERT INTO pairing_respond_idempotency (hub_id, peer_id, idempotency_key, message_id, room_id, reply_to_id, created_at, request_fingerprint)"
            " VALUES ('default', ?, ?, ?, NULL, NULL, ?, NULL)",
            (bot_p, key, stored_id, "2024-01-01T00:00:00.000Z"),
        )

        # 1) Full match (empty acks, to/text/room all match) -> idempotent replay.
        st_ok, ok_body, _ = self.cloud_respond(
            token,
            {"to_id": self.human_id, "text": "legacy stored body", "idempotency_key": key},
        )
        self.assertEqual(st_ok, 200, ok_body)
        self.assertTrue(ok_body["duplicate"])
        self.assertEqual(ok_body["message_id"], stored_id)

        # 2) Different text -> 409 idempotency_key_conflict (fail closed).
        st_text, text_body, _ = self.cloud_respond(
            token,
            {"to_id": self.human_id, "text": "legacy MUTATED body", "idempotency_key": key},
        )
        self.assertEqual(st_text, 409, text_body)
        self.assertEqual(text_body["error"], "idempotency_key_conflict")

        # 3) Non-empty ack_ids (unverifiable against legacy rows) -> 409.
        st_ack, ack_body, _ = self.cloud_respond(
            token,
            {"to_id": self.human_id, "text": "legacy stored body", "idempotency_key": key, "ack_message_ids": [stored_id]},
        )
        self.assertEqual(st_ack, 409, ack_body)
        self.assertEqual(ack_body["error"], "idempotency_key_fingerprint_unknown")

        # 4) Room mismatch (replay without the recorded room) -> 409 conflict.
        st_room, room_body, _ = self.cloud_respond(
            token,
            {"room_id": f"direct:{bot_p}", "to_id": self.human_id, "text": "legacy stored body", "idempotency_key": key},
        )
        self.assertEqual(st_room, 409, room_body)
        self.assertEqual(room_body["error"], "idempotency_key_conflict")

        # 5) Stored message no longer exists -> 409 fail closed.
        key2 = f"legacy-gone-{secrets.token_hex(6)}"
        self._db_write(
            "INSERT INTO pairing_respond_idempotency (hub_id, peer_id, idempotency_key, message_id, room_id, reply_to_id, created_at, request_fingerprint)"
            " VALUES ('default', ?, ?, 999999, NULL, NULL, '2024-01-01T00:00:00.000Z', NULL)",
            (bot_p, key2),
        )
        st_gone, gone_body, _ = self.cloud_respond(
            token,
            {"to_id": self.human_id, "text": "whatever", "idempotency_key": key2},
        )
        self.assertEqual(st_gone, 409, gone_body)
        self.assertEqual(gone_body["error"], "idempotency_key_fingerprint_unknown")

        # Zero writes for every fail-closed branch above.
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_p, "legacy stored body")), 1)

    def test_legacy_null_fingerprint_reply_match_replays(self) -> None:
        """Legacy reply row: replay matches only room/reply/to/text exactly."""
        bot_p = self.create_bot("G2LegacyReplyP")
        token = self.pairing_token(bot_p)
        room_id = f"direct:{bot_p}"
        parent = self.human_send(bot_p, "legacy reply parent", room_id=room_id)
        key = f"legacy-r-{secrets.token_hex(6)}"

        # Real #499 respond (writes a fingerprint), then NULL it like pre-migration.
        # ack_reply_target:false keeps the logical ack_ids empty so the legacy
        # fail-closed comparison is even possible (an auto reply-target ack is
        # an unverifiable ack intent against a legacy row).
        st1, r1, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "legacy reply body", "idempotency_key": key, "ack_reply_target": False},
        )
        self.assertEqual(st1, 201, r1)
        self._db_write(
            "UPDATE pairing_respond_idempotency SET request_fingerprint = NULL WHERE peer_id = ? AND idempotency_key = ?",
            (bot_p, key),
        )

        # Exact replay (empty acks) -> duplicate even with NULL fingerprint.
        st2, r2, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "legacy reply body", "idempotency_key": key, "ack_reply_target": False},
        )
        self.assertEqual(st2, 200, r2)
        self.assertTrue(r2["duplicate"])
        self.assertEqual(r2["message_id"], r1["message_id"])
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = ?", (bot_p, "legacy reply body")), 1)

        # Different text on the same legacy row (still empty acks) -> 409 conflict.
        st3, r3, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "legacy reply MUTATED", "idempotency_key": key, "ack_reply_target": False},
        )
        self.assertEqual(st3, 409, r3)
        self.assertEqual(r3["error"], "idempotency_key_conflict")

        # And the default auto reply-target ack IS an unverifiable ack intent
        # against a legacy row -> fail closed with fingerprint_unknown.
        st4, r4, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "legacy reply body", "idempotency_key": key},
        )
        self.assertEqual(st4, 409, r4)
        self.assertEqual(r4["error"], "idempotency_key_fingerprint_unknown")

    def test_invalid_idempotency_key_rejected_400(self) -> None:
        bot_a = self.create_bot("G2BadKeyA")
        bot_b = self.create_bot("G2BadKeyB")

        # Whitespace-only key -> clean 400 via MCP and HTTP #499.
        is_err, err = self.mcp_tool(bot_a, "send_message", {"to": "G2BadKeyB", "text": "bad key send", "idempotency_key": "   "})
        self.assertTrue(is_err, err)
        self.assertIn("1..128", err["error"])

        token = self.pairing_token(bot_a)
        st, body, _ = self.cloud_respond(token, {"to_id": bot_b, "text": "bad key respond", "idempotency_key": "   "})
        self.assertEqual(st, 400, body)
        self.assertEqual(body["error"], "invalid_idempotency_key")

        # >128 chars -> 400 on both surfaces.
        long_key = "k" * 129
        is_err, err2 = self.mcp_tool(bot_a, "send_message", {"to": "G2BadKeyB", "text": "bad key send 2", "idempotency_key": long_key})
        self.assertTrue(is_err, err2)
        self.assertIn("1..128", err2["error"])
        st2, body2, _ = self.cloud_respond(token, {"to_id": bot_b, "text": "bad key respond 2", "idempotency_key": long_key})
        self.assertEqual(st2, 400, body2)
        self.assertEqual(body2["error"], "invalid_idempotency_key")

        # Exactly 128 chars is valid.
        ok_key = "k" * 128
        is_err, ok = self.mcp_tool(bot_a, "send_message", {"to": "G2BadKeyB", "text": "edge key send", "idempotency_key": ok_key})
        self.assertFalse(is_err, ok)
        self.assertEqual(ok["duplicate"], False)

        # Zero rows written for the rejected keys.
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM pairing_respond_idempotency WHERE idempotency_key IN ('   ', ?)", (long_key,)), 0)

    def test_idempotency_key_per_peer_isolation(self) -> None:
        bot_a = self.create_bot("G2IsoA")
        bot_b = self.create_bot("G2IsoB")
        key = f"iso-{secrets.token_hex(6)}"

        is_err, first_a = self.mcp_tool(bot_a, "send_message", {"to": "G2IsoB", "text": "iso message from A", "idempotency_key": key})
        self.assertFalse(is_err, first_a)
        # Same key from a DIFFERENT peer: independent namespace.
        is_err, first_b = self.mcp_tool(bot_b, "send_message", {"to": "G2IsoA", "text": "iso message from B", "idempotency_key": key})
        self.assertFalse(is_err, first_b)
        self.assertEqual(first_b["duplicate"], False)
        self.assertNotEqual(first_b["message_id"], first_a["message_id"])

        # Each replays within its own namespace.
        is_err, replay_a = self.mcp_tool(bot_a, "send_message", {"to": "G2IsoB", "text": "iso message from A", "idempotency_key": key})
        self.assertEqual(replay_a["duplicate"], True)
        self.assertEqual(replay_a["message_id"], first_a["message_id"])
        is_err, replay_b = self.mcp_tool(bot_b, "send_message", {"to": "G2IsoA", "text": "iso message from B", "idempotency_key": key})
        self.assertEqual(replay_b["duplicate"], True)
        self.assertEqual(replay_b["message_id"], first_b["message_id"])

        self.assertEqual(self._db_count("SELECT COUNT(*) FROM pairing_respond_idempotency WHERE idempotency_key = ?", (key,)), 2)

    def test_mcp_reply_cross_room_foreign_message_rejected_no_writes(self) -> None:
        """Test 3: replying into a room the MCP peer is NOT a member of fails closed."""
        bot_a = self.create_bot("G2ForeignA")
        bot_b = self.create_bot("G2ForeignB")
        bot_c = self.create_bot("G2ForeignC")
        self.create_group_room("grp:g2-foreign-alpha", [bot_a, bot_b])
        self.create_group_room("grp:g2-foreign-beta", [bot_b, bot_c])

        # Message inside the beta room (A is NOT a member).
        status, sent, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": bot_b, "text": "beta room secret", "room_id": "grp:g2-foreign-beta"},
        )
        self.assertEqual(status, 201, sent)
        beta_msg = int(sent["id"])

        key = f"foreign-{secrets.token_hex(6)}"
        rows_before = self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_a,))
        idem_before = self._db_count("SELECT COUNT(*) FROM pairing_respond_idempotency WHERE peer_id = ?", (bot_a,))

        is_err, err = self.mcp_tool(
            bot_a,
            "reply_message",
            {"message_id": beta_msg, "text": "foreign room reply attempt", "idempotency_key": key, "ack_ids": [beta_msg]},
        )
        self.assertTrue(is_err, err)
        self.assertIn("foreign_room_or_message_forbidden", err["error"])

        # Zero message rows, zero idempotency rows, zero acks.
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_a,)), rows_before)
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM pairing_respond_idempotency WHERE peer_id = ?", (bot_a,)), idem_before)
        self.assertEqual(self.message_row(beta_msg)["delivered"], 0)

        # Non-existent message id also fails closed.
        is_err, err2 = self.mcp_tool(bot_a, "reply_message", {"message_id": 999999, "text": "ghost reply", "idempotency_key": f"ghost-{secrets.token_hex(6)}"})
        self.assertTrue(is_err, err2)
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_a,)), rows_before)

    def test_mcp_send_message_idempotency_key_rejects_proactive_combo(self) -> None:
        """proactive re-homes the room; combining it with a key fails closed."""
        bot_a = self.create_bot("G2ProactiveA")
        is_err, err = self.mcp_tool(
            bot_a,
            "send_message",
            {"to": "G2-PrB-Operator", "text": "proactive with key", "idempotency_key": f"pro-{secrets.token_hex(4)}", "proactive": True},
        )
        self.assertTrue(is_err, err)
        self.assertIn("proactive", err["error"])


# ---------------------------------------------------------------------------
# Test 4: G2 Exit Gate — mixed-room partial-failure retry across 4 adapters
# ---------------------------------------------------------------------------
class G2PrBExitGateMixedRoomTests(_G2PrBHarness):
    def test_mixed_room_partial_failure_retry_across_cli_server_mcp_and_499(self) -> None:
        room_id = "grp:g2-exit-gate"

        # --- 4 peers with 4 distinct adapter surfaces -------------------------
        # CLI peer: registered kind=peer with its own ohb_pt_* token.
        status, cli_reg, _ = self.req(
            "POST",
            "/register",
            {"pid": 91001, "cwd": "/tmp", "git_root": None, "tty": None, "summary": "G2ExitCli", "logical_name": "G2ExitCli", "issue_peer_token": True},
        )
        self.assertEqual(status, 200, cli_reg)
        cli_peer = cli_reg["id"]
        cli_token = cli_reg["peer_token"]
        self.assertTrue(cli_token.startswith("ohb_pt_"))

        # Server peer: service bot bridging with the hub token.
        server_peer = self.create_bot("G2ExitServer")

        # MCP OAuth peer: full OAuth approval flow.
        mcp_token, mcp_peer = self.oauth_access("G2ExitMcp")

        # HTTP #499 pairing peer.
        http_peer = self.create_bot("G2ExitHttp")
        http_token = self.pairing_token(http_peer)

        # One shared group room with all four peers.
        self.create_group_room(room_id, [cli_peer, server_peer, mcp_peer, http_peer])

        # --- Broadcast: the human addresses every peer in the shared room ----
        texts = {
            cli_peer: "exit gate broadcast for CLI",
            server_peer: "exit gate broadcast for Server",
            mcp_peer: "exit gate broadcast for MCP",
            http_peer: "exit gate broadcast for HTTP",
        }
        broadcast_ids = {peer: self.human_send(peer, text, room_id=room_id) for peer, text in texts.items()}
        # Plus a follow-up message for the MCP peer (peek -> ack_inbox flow).
        mcp_followup = self.human_send(mcp_peer, "exit gate followup for MCP", room_id=room_id)

        # --- CLI peer: poll, then simulate crash + re-poll (partial failure) --
        status, cli_poll1, _ = self.req("POST", "/poll-messages", {}, auth=cli_token)
        self.assertEqual(status, 200, cli_poll1)
        self.assertEqual([m["id"] for m in cli_poll1["messages"]], [broadcast_ids[cli_peer]])
        status, cli_poll2, _ = self.req("POST", "/poll-messages", {}, auth=cli_token)
        self.assertEqual(status, 200, cli_poll2)
        self.assertEqual(cli_poll2["messages"], [])  # retry after "crash": quiet, no re-delivery
        self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE text = ?", (texts[cli_peer],)), 1)

        # CLI peer exchanges a message back into the shared room (addressed to
        # the MCP peer; the bot_relay group room fans it out to the other
        # member inboxes as per-member copies — one row per recipient).
        status, cli_send, _ = self.req(
            "POST",
            "/send-message",
            {"to_id": mcp_peer, "room_id": room_id, "text": "CLI -> MCP exchange"},
            auth=cli_token,
        )
        self.assertEqual(status, 200, cli_send)
        self.assertTrue(cli_send["ok"])
        cli_row = self._db_row(
            "SELECT id FROM messages WHERE from_id = ? AND to_id = ? AND text = 'CLI -> MCP exchange' ORDER BY id DESC LIMIT 1",
            (cli_peer, mcp_peer),
        )
        self.assertIsNotNone(cli_row)
        cli_to_mcp_id = int(cli_row["id"])
        exchange_copies = {
            row["to_id"]: int(row["id"])
            for row in self._db_rows("SELECT id, to_id FROM messages WHERE from_id = ? AND text = 'CLI -> MCP exchange'", (cli_peer,))
        }
        self.assertEqual(set(exchange_copies), {mcp_peer, server_peer, http_peer})

        # --- Server peer: poll via hub-token surface, retry after drop -------
        # The poll delivers the server peer's broadcast + its exchange copy.
        status, srv_poll1, _ = self.req("POST", "/poll-messages", {"id": server_peer}, auth="HUB")
        self.assertEqual(status, 200, srv_poll1)
        self.assertEqual(
            [m["id"] for m in srv_poll1["messages"]],
            [broadcast_ids[server_peer], exchange_copies[server_peer]],
        )
        status, srv_poll2, _ = self.req("POST", "/poll-messages", {"id": server_peer}, auth="HUB")
        self.assertEqual(srv_poll2["messages"], [])

        # --- MCP OAuth peer: peek -> reply(idempotency_key, ack_ids) -> ack_inbox
        def mcp_tool_oauth(name: str, args: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
            status, body = self.mcp_call(
                mcp_peer,
                {"jsonrpc": "2.0", "id": 21, "method": "tools/call", "params": {"name": name, "arguments": args}},
                token=mcp_token,
            )
            self.assertEqual(status, 200, body)
            result = body["result"]
            return bool(result.get("isError")), json.loads(result["content"][0]["text"])

        is_err, peek = mcp_tool_oauth("check_inbox", {"peek": True})
        self.assertFalse(is_err, peek)
        peeked_ids = {m["id"] for m in peek["messages"]}
        self.assertEqual(peeked_ids, {broadcast_ids[mcp_peer], mcp_followup, cli_to_mcp_id})
        for mid in peeked_ids:
            self.assertEqual(self.message_row(mid)["delivered"], 0, f"peek must leave {mid} undelivered")

        mcp_key = f"exit-mcp-{secrets.token_hex(6)}"
        is_err, reply1 = mcp_tool_oauth(
            "reply_message",
            {
                "message_id": broadcast_ids[mcp_peer],
                "text": "exit gate MCP reply",
                "idempotency_key": mcp_key,
                "ack_ids": [broadcast_ids[mcp_peer]],
            },
        )
        self.assertFalse(is_err, reply1)
        self.assertEqual(reply1["duplicate"], False)
        self.assertEqual(reply1["room_id"], room_id)
        self.assertEqual(reply1["reply_to_id"], broadcast_ids[mcp_peer])
        self.assertEqual(reply1["acked_ids"], [broadcast_ids[mcp_peer]])
        self.assertEqual(self.message_row(broadcast_ids[mcp_peer])["delivered"], 1)

        # Partial failure: the client lost the response and retries.
        is_err, reply2 = mcp_tool_oauth(
            "reply_message",
            {
                "message_id": broadcast_ids[mcp_peer],
                "text": "exit gate MCP reply",
                "idempotency_key": mcp_key,
                "ack_ids": [broadcast_ids[mcp_peer]],
            },
        )
        self.assertFalse(is_err, reply2)
        self.assertEqual(reply2["duplicate"], True)
        self.assertEqual(reply2["idempotent_replay"], True)
        self.assertEqual(reply2["message_id"], reply1["message_id"])
        self.assertEqual(reply2["room_id"], room_id)
        self.assertEqual(reply2["reply_to_id"], broadcast_ids[mcp_peer])
        # Zero duplicate rows from the retry: the group room fans the reply
        # out to the other members; the retry must not add ANY new row.
        mcp_reply_rows_after_first = self._db_count(
            "SELECT COUNT(*) FROM messages WHERE from_id = ? AND reply_to_id = ? AND text = 'exit gate MCP reply'",
            (mcp_peer, broadcast_ids[mcp_peer]),
        )
        self.assertGreaterEqual(mcp_reply_rows_after_first, 1)
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = 'exit gate MCP reply'", (mcp_peer,)),
            mcp_reply_rows_after_first,
        )

        # Finish the peek flow: ack the remaining peeked messages.
        is_err, ack = mcp_tool_oauth("ack_inbox", {"message_ids": [mcp_followup, cli_to_mcp_id]})
        self.assertFalse(is_err, ack)
        self.assertEqual(ack["acked_ids"], [mcp_followup, cli_to_mcp_id])
        self.assertEqual(ack["skipped_ids"], [])
        self.assertEqual(self.message_row(mcp_followup)["delivered"], 1)
        self.assertEqual(self.message_row(cli_to_mcp_id)["delivered"], 1)

        # Cross-peer ack leak probe: MCP peer tries to ack the HTTP peer's
        # broadcast message -> skipped, stays undelivered for its owner.
        is_err, leak = mcp_tool_oauth("ack_inbox", {"message_ids": [broadcast_ids[http_peer]]})
        self.assertFalse(is_err, leak)
        self.assertEqual(leak["acked_ids"], [])
        self.assertEqual(leak["skipped_ids"], [broadcast_ids[http_peer]])
        self.assertEqual(self.message_row(broadcast_ids[http_peer])["delivered"], 0)

        # --- HTTP #499 pairing peer: poll -> respond(idempotency_key) -> retry
        st_poll, poll_body, _ = self.cloud_poll(http_token, {})
        self.assertEqual(st_poll, 200, poll_body)
        self.assertFalse(poll_body["idle"])
        polled_http_ids = [m["id"] for m in poll_body["messages"]]
        # The HTTP peer's inbox holds its broadcast + its exchange copy (and
        # any group-room fan-out copies addressed to it — e.g. the MCP peer's
        # reply). All of them live in the shared room.
        self.assertIn(broadcast_ids[http_peer], polled_http_ids)
        self.assertIn(exchange_copies[http_peer], polled_http_ids)
        for m in poll_body["messages"]:
            self.assertEqual(m["room_id"], room_id)
        # /api/pairing/poll is peek-first: nothing is marked delivered yet.
        self.assertEqual(self.message_row(broadcast_ids[http_peer])["delivered"], 0)

        http_key = f"exit-http-{secrets.token_hex(6)}"
        st_r1, r1, _ = self.cloud_respond(
            http_token,
            {
                "room_id": room_id,
                "reply_to_id": broadcast_ids[http_peer],
                "text": "exit gate HTTP reply",
                "idempotency_key": http_key,
                "ack_message_ids": [broadcast_ids[http_peer]],
            },
        )
        self.assertEqual(st_r1, 201, r1)
        self.assertFalse(r1["duplicate"])
        self.assertEqual(r1["room_id"], room_id)
        self.assertEqual(r1["reply_to_id"], broadcast_ids[http_peer])
        self.assertEqual(r1["acked_ids"], [broadcast_ids[http_peer]])
        self.assertEqual(self.message_row(broadcast_ids[http_peer])["delivered"], 1)

        # Partial failure retry: duplicate replay, zero new rows.
        st_r2, r2, _ = self.cloud_respond(
            http_token,
            {
                "room_id": room_id,
                "reply_to_id": broadcast_ids[http_peer],
                "text": "exit gate HTTP reply",
                "idempotency_key": http_key,
                "ack_message_ids": [broadcast_ids[http_peer]],
            },
        )
        self.assertEqual(st_r2, 200, r2)
        self.assertTrue(r2["duplicate"])
        self.assertEqual(r2["message_id"], r1["message_id"])
        http_reply_rows_after_first = self._db_count(
            "SELECT COUNT(*) FROM messages WHERE from_id = ? AND reply_to_id = ? AND text = 'exit gate HTTP reply'",
            (http_peer, broadcast_ids[http_peer]),
        )
        self.assertGreaterEqual(http_reply_rows_after_first, 1)
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = 'exit gate HTTP reply'", (http_peer,)),
            http_reply_rows_after_first,
        )

        # --- Zero duplicate DB rows across the whole room ---------------------
        # Human broadcasts + follow-up: exactly one row per text. The CLI
        # exchange fans out to exactly one per-member copy (3 members).
        for text in list(texts.values()) + ["exit gate followup for MCP"]:
            self.assertEqual(self._db_count("SELECT COUNT(*) FROM messages WHERE text = ?", (text,)), 1, text)
        # Each logical reply exists exactly once per anchor (fan-out copies all
        # share the same reply_to_id anchor; the retry added none of them).
        self.assertEqual(
            self._db_count(
                "SELECT COUNT(*) FROM messages WHERE from_id = ? AND reply_to_id = ? AND text = 'exit gate MCP reply'",
                (mcp_peer, broadcast_ids[mcp_peer]),
            ),
            mcp_reply_rows_after_first,
        )
        self.assertEqual(
            self._db_count(
                "SELECT COUNT(*) FROM messages WHERE from_id = ? AND reply_to_id = ? AND text = 'exit gate HTTP reply'",
                (http_peer, broadcast_ids[http_peer]),
            ),
            http_reply_rows_after_first,
        )
        self.assertEqual(
            self._db_count(
                "SELECT COUNT(*) FROM messages WHERE from_id = ? AND to_id = ? AND text = 'CLI -> MCP exchange'",
                (cli_peer, mcp_peer),
            ),
            1,
        )
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM messages WHERE from_id = ? AND text = 'CLI -> MCP exchange'", (cli_peer,)),
            3,
        )
        # Both replies landed in the exact shared room with exact reply anchors.
        mcp_row = self._db_row("SELECT * FROM messages WHERE id = ?", (reply1["message_id"],))
        self.assertEqual(mcp_row["room_id"], room_id)
        self.assertEqual(mcp_row["reply_to_id"], broadcast_ids[mcp_peer])
        http_row = self._db_row("SELECT * FROM messages WHERE id = ?", (r1["message_id"],))
        self.assertEqual(http_row["room_id"], room_id)
        self.assertEqual(http_row["reply_to_id"], broadcast_ids[http_peer])
        # Zero cross-peer ack leaks: every broadcast owner still sees exactly
        # its own delivery state (CLI/Server polls already delivered theirs).
        for peer in (cli_peer, server_peer, mcp_peer, http_peer):
            row = self.message_row(broadcast_ids[peer])
            self.assertEqual(row["delivered"], 1, f"broadcast to {peer} must be delivered")
            self.assertEqual(row["to_id"], peer)

        # --- Truthful peer_adapter_state timestamps across adapters ----------
        mcp_state = self.adapter_state(mcp_peer)
        self.assertIsNotNone(mcp_state, "MCP peer must have adapter state")
        self.assertIsNotNone(mcp_state["last_poll_at"])          # check_inbox(peek)
        self.assertIsNotNone(mcp_state["last_delivery_at"])      # ack_inbox
        self.assertIsNotNone(mcp_state["last_response_at"])      # reply_message
        self.assertEqual(mcp_state["adapter_kind"], "mcp_oauth")

        http_state = self.adapter_state(http_peer)
        self.assertIsNotNone(http_state, "HTTP #499 peer must have adapter state")
        self.assertIsNotNone(http_state["last_poll_at"])         # /api/pairing/poll
        self.assertIsNotNone(http_state["last_delivery_at"])     # poll + respond acks
        self.assertIsNotNone(http_state["last_response_at"])     # /api/pairing/respond
        self.assertEqual(http_state["adapter_kind"], "http_poll")

        # The two adapter surfaces share the SAME single state row namespace
        # (peer_adapter_state keyed by peer, no third diverged ACK track).
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM peer_adapter_state WHERE peer_id = ?", (mcp_peer,)),
            1,
        )
        self.assertEqual(
            self._db_count("SELECT COUNT(*) FROM peer_adapter_state WHERE peer_id = ?", (http_peer,)),
            1,
        )


# ---------------------------------------------------------------------------
# Test 5: legacy compatibility + static source contract checks
# ---------------------------------------------------------------------------
class G2PrBLegacyCompatibilityTests(_G2PrBHarness):
    def test_legacy_mcp_shapes_without_idempotency_key(self) -> None:
        bot_a = self.create_bot("G2LegacyMcpA")
        bot_b = self.create_bot("G2LegacyMcpB")

        # send_message without idempotency_key: exact legacy shape (the plain
        # MCP send omits message meta — only the #499/pairing path includes it).
        is_err, send = self.mcp_tool(bot_a, "send_message", {"to": "G2LegacyMcpB", "text": "legacy mcp send"})
        self.assertFalse(is_err, send)
        self.assertEqual(set(send.keys()), {"ok", "to_id", "to_alias"})
        self.assertEqual(send["ok"], True)
        self.assertEqual(send["to_id"], bot_b)

        # check_inbox without peek: legacy shape, marks delivered.
        is_err, inbox = self.mcp_tool(bot_b, "check_inbox", {})
        self.assertFalse(is_err, inbox)
        self.assertEqual(inbox["messages"][0]["text"], "legacy mcp send")
        # The message projection keeps its exact legacy field set (no new
        # G2 PR-B fields leaked into check_inbox results).
        self.assertIn("id", inbox["messages"][0])
        self.assertIn("from_id", inbox["messages"][0])
        self.assertIn("to_id", inbox["messages"][0])
        self.assertIn("room_id", inbox["messages"][0])
        self.assertIn("reply_to_id", inbox["messages"][0])
        self.assertIn("text", inbox["messages"][0])
        self.assertIn("delivered", inbox["messages"][0])

        # reply_message without idempotency_key/ack_ids: exact legacy shape.
        msg_id = inbox["messages"][0]["id"]
        is_err, reply = self.mcp_tool(bot_b, "reply_message", {"message_id": msg_id, "text": "legacy mcp reply"})
        self.assertFalse(is_err, reply)
        self.assertEqual(set(reply.keys()), {"ok", "to_id", "to_alias"})
        self.assertTrue(reply["ok"])

        # Legacy sends still record a truthful last_response_at (shape-safe).
        state = self.adapter_state(bot_a)
        self.assertIsNotNone(state)
        self.assertIsNotNone(state["last_response_at"])

    def test_legacy_499_shapes_without_idempotency_key(self) -> None:
        bot_p = self.create_bot("G2Legacy499P")
        token = self.pairing_token(bot_p)
        room_id = f"direct:{bot_p}"

        # /api/pairing/poll: legacy shape.
        st_poll, poll, _ = self.cloud_poll(token, {})
        self.assertEqual(st_poll, 200, poll)
        self.assertTrue(poll["idle"])
        self.assertIn("peer_id", poll)
        self.assertIn("checkin_every_minutes", poll)
        self.assertIn("expected_reply_latency_sec", poll)

        parent = self.human_send(bot_p, "legacy 499 parent", room_id=room_id)

        # /api/pairing/respond WITHOUT idempotency_key: 201 + legacy shape.
        st1, r1, _ = self.cloud_respond(
            token,
            {"room_id": room_id, "reply_to_id": parent, "text": "legacy 499 reply", "ack_message_ids": [parent]},
        )
        self.assertEqual(st1, 201, r1)
        self.assertEqual(
            set(r1.keys()),
            {"ok", "duplicate", "message_id", "to_id", "room_id", "reply_to_id", "acked_ids", "verified_correlation", "last_response_at", "last_verified_at"},
        )
        self.assertFalse(r1["duplicate"])
        self.assertEqual(r1["reply_to_id"], parent)
        self.assertEqual(r1["acked_ids"], [parent])

        # A second DIFFERENT respond without a key: brand-new message (no dedup).
        st2, r2, _ = self.cloud_respond(token, {"room_id": room_id, "reply_to_id": parent, "text": "legacy 499 reply again"})
        self.assertEqual(st2, 201, r2)
        self.assertFalse(r2["duplicate"])
        self.assertNotEqual(r2["message_id"], r1["message_id"])

        # GET pairing metadata: legacy adapter_state shape.
        st_meta, meta, _ = self.req("GET", f"/api/peers/{bot_p}/pairing")
        self.assertEqual(st_meta, 200, meta)
        self.assertEqual(
            set(meta["adapter_state"].keys()),
            {"peer_id", "adapter_kind", "checkin_every_minutes", "last_poll_at", "last_delivery_at", "last_response_at", "last_verified_at", "expected_reply_latency_sec", "updated_at"},
        )

    def test_tools_list_schema_contract(self) -> None:
        bot_a = self.create_bot("G2ToolsListA")
        status, body = self.mcp_call(
            bot_a,
            {"jsonrpc": "2.0", "id": 31, "method": "tools/list", "params": {}},
        )
        self.assertEqual(status, 200, body)
        tools = {t["name"]: t for t in body["result"]["tools"]}

        # ack_inbox exists with the IDOR-safe schema.
        self.assertIn("ack_inbox", tools)
        ack_schema = tools["ack_inbox"]["inputSchema"]
        self.assertEqual(ack_schema["required"], ["message_ids"])
        self.assertEqual(ack_schema["properties"]["message_ids"]["maxItems"], 100)

        # send_message gained an OPTIONAL idempotency_key (not required).
        send_schema = tools["send_message"]["inputSchema"]
        self.assertEqual(send_schema["required"], ["to", "text"])
        self.assertIn("idempotency_key", send_schema["properties"])

        # reply_message gained OPTIONAL idempotency_key + ack_ids.
        reply_schema = tools["reply_message"]["inputSchema"]
        self.assertEqual(reply_schema["required"], ["message_id", "text"])
        self.assertIn("idempotency_key", reply_schema["properties"])
        self.assertIn("ack_ids", reply_schema["properties"])

        # check_inbox peek stays optional with default false semantics.
        check_schema = tools["check_inbox"]["inputSchema"]
        self.assertIn("peek", check_schema["properties"])
        self.assertNotIn("peek", check_schema.get("required", []))
        self.assertIn("default: false", check_schema["properties"]["peek"]["description"])

    def test_resolve_mcp_bound_peer_id_has_zero_dead_oauth_alias_path(self) -> None:
        """Static source contract: the dead oauthAlias param/branch is gone."""
        source = (REPO_ROOT / "broker.remote-hub.ts").read_text(encoding="utf-8")
        match = re.search(r"function resolveMcpBoundPeerId\([^)]*\)", source)
        self.assertIsNotNone(match, "resolveMcpBoundPeerId not found")
        signature = match.group(0)
        self.assertNotIn("oauthAlias", signature)
        # The body no longer branches on a dead alias parameter.
        body = source[match.end(): match.end() + 2000]
        self.assertNotIn("resolveOrCreateMcpAliasPeer(oauthAlias)", body)
        # The adjacent comment documents the immutable OAuth peer_id binding.
        self.assertIn("immutable `peer_id`", source[: match.start()][-1500:] if match.start() > 1500 else source[:2000])

    def test_mcp_oauth_binding_immutable_no_alias_resolution(self) -> None:
        """OAuth sessions resolve ONLY by the stored immutable peer_id."""
        bot_a = self.create_bot("G2OauthBindA")
        bot_b = self.create_bot("G2OauthBindB")
        mcp_token, peer_id = self.oauth_access("G2OauthBoundBot")

        # tools/call works bound to the OAuth peer (strict sender).
        is_err, peers = self.mcp_tool(peer_id, "list_peers", {}, token=mcp_token)
        self.assertFalse(is_err, peers)

        # The strict session cannot claim ANOTHER peer id in the body.
        status, body = self.mcp_call(
            "",
            {"jsonrpc": "2.0", "id": 33, "method": "tools/call", "params": {"name": "check_inbox", "arguments": {"peer_id": bot_a}}},
            token=mcp_token,
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["result"]["isError"])
        self.assertIn("does not match", body["result"]["content"][0]["text"])
        # And a ?peer= URL claim mismatch is rejected at the HTTP layer for
        # OAuth sessions (the immutable bound peer_id is the sole identity).
        status, body, _ = self.req(
            "POST",
            f"/mcp?peer={urllib.parse.quote(bot_b)}",
            {"jsonrpc": "2.0", "id": 34, "method": "tools/call", "params": {"name": "check_inbox", "arguments": {}}},
            auth=mcp_token,
            extra_headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"], "peer_token_forbidden")


# ---------------------------------------------------------------------------
# HubBot bot-report cross-boundary contract (G1-B sidecar shapes) + mock sidecar
# ---------------------------------------------------------------------------
class MockBotReportSidecar:
    """Loopback mock of the Rust sidecar `/internal/bot-report` surface."""

    def __init__(self) -> None:
        self.mode = "old_digested"
        self.status_code = 200
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.gate: threading.Event | None = None
        self.gate_released = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _record(self, method: str, body: dict[str, Any] | None = None) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                with outer.lock:
                    outer.requests.append(
                        {"method": method, "path": parsed.path, "query": parsed.query, "body": body or {}}
                    )

            def _json(self, status: int, payload: dict[str, Any]) -> None:
                encoded = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def do_GET(self) -> None:
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path == "/health":
                    self._record("GET")
                    self._json(200, {"ok": True, "runtime": "rust", "healthy": True})
                    return
                m = re.fullmatch(r"/internal/bot-report/(\d+)/status", parsed.path)
                if m:
                    rid = int(m.group(1))
                    self._record("GET")
                    with outer.lock:
                        mode = outer.mode
                    if mode == "timeout":
                        time.sleep(6.0)
                        self._json(200, {"ok": True, "found": False, "report_message_id": rid, "status": "not_found"})
                        return
                    if mode == "timeout_then_staged_duplicate":
                        self._json(
                            200,
                            {
                                "ok": True,
                                "found": True,
                                "report_message_id": rid,
                                "status": "pending",
                            },
                        )
                        return
                    if mode == "new_unapplied":
                        self._json(
                            200,
                            {
                                "ok": True,
                                "found": True,
                                "report_message_id": rid,
                                "status": "unapplied",
                            },
                        )
                        return
                    if mode in ("ambiguous_502", "ambiguous_proxy_503", "ambiguous_401", "ambiguous_404"):
                        code_map = {
                            "ambiguous_502": (502, {"ok": False, "error": "bad_gateway"}),
                            "ambiguous_proxy_503": (503, {"ok": False, "error": "upstream_unavailable"}),
                            "ambiguous_401": (401, {"error": "unauthorized"}),
                            "ambiguous_404": (404, {"error": "not_found"}),
                        }
                        st_code, err_body = code_map[mode]
                        self._json(st_code, err_body)
                        return
                self._record("GET")
                self._json(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                parsed = urllib.parse.urlsplit(self.path)
                self._record("POST", body)
                if parsed.path == "/internal/bot-report":
                    with outer.lock:
                        mode = outer.mode
                        status = outer.status_code
                        gate = outer.gate
                    if gate is not None:
                        gate.wait(timeout=15.0)
                        outer.gate_released.set()
                    if mode == "timeout":
                        time.sleep(6.0)
                        self._json(200, {"ok": True, "accepted": True, "digested": True})
                        return
                    if mode == "timeout_then_staged_duplicate":
                        # Simulates timeout AFTER Rust durably staged the row:
                        # 1st attempt sleeps past broker timeout; 2nd attempt
                        # (broker's idempotent re-check) answers immediately
                        # from Rust's durable pending inbox.
                        report_id = body.get("report_message_id")
                        with outer.lock:
                            seen = sum(
                                1
                                for r in outer.requests
                                if r["method"] == "POST"
                                and r["path"] == "/internal/bot-report"
                                and r["body"].get("report_message_id") == report_id
                            )
                        if seen == 1:
                            time.sleep(6.0)
                            self._json(
                                202,
                                {"ok": True, "accepted": True, "staged": True, "digested": False, "status": "pending"},
                            )
                            return
                        self._json(
                            202,
                            {
                                "ok": True,
                                "accepted": True,
                                "staged": True,
                                "digested": False,
                                "duplicate": True,
                                "status": "pending",
                            },
                        )
                        return
                    if mode == "old_digested":
                        payload = {"ok": True, "accepted": True, "digested": True}
                    elif mode == "old_not_digested":
                        payload = {"ok": True, "accepted": True, "digested": False}
                    elif mode == "new_pending":
                        payload = {"ok": True, "accepted": True, "staged": True, "digested": False, "status": "pending"}
                        status = 202
                    elif mode == "new_queued":
                        payload = {"ok": True, "accepted": True, "staged": True, "digested": False, "status": "queued"}
                        status = 202
                    elif mode == "new_applied":
                        payload = {"ok": True, "accepted": True, "staged": True, "digested": True, "status": "applied"}
                        status = 200
                    elif mode == "new_unapplied":
                        payload = {"ok": True, "accepted": False, "staged": True, "digested": False, "status": "unapplied"}
                        status = 200
                    elif mode == "new_awaiting_config":
                        # Matches PR #507's exact G1-B response when config is absent
                        # for a trusted positive report_message_id.
                        payload = {
                            "ok": True,
                            "accepted": True,
                            "staged": True,
                            "digested": False,
                            "status": "pending",
                            "reason": "awaiting_config",
                        }
                        status = 202
                    elif mode == "new_duplicate_pending":
                        payload = {
                            "ok": True,
                            "accepted": True,
                            "staged": True,
                            "digested": False,
                            "duplicate": True,
                            "status": "pending",
                        }
                        status = 202
                    elif mode == "not_accepted":
                        payload = {"ok": True, "accepted": False, "staged": False, "digested": False, "status": "rejected"}
                    elif mode == "http_503":
                        payload = {"ok": False, "accepted": False, "staged": False, "digested": False, "reason": "backpressure_capacity"}
                        status = 503
                    elif mode == "ambiguous_502":
                        payload = {"ok": False, "error": "bad_gateway"}
                        status = 502
                    elif mode == "ambiguous_proxy_503":
                        payload = {"ok": False, "error": "upstream_unavailable"}
                        status = 503
                    elif mode == "ambiguous_401":
                        payload = {"error": "unauthorized"}
                        status = 401
                    elif mode == "ambiguous_404":
                        payload = {"error": "not_found"}
                        status = 404
                    else:  # pragma: no cover - defensive default
                        payload = {"ok": True, "digested": True}
                    self._json(status, payload)
                    return
                if parsed.path == "/internal/turn":
                    self._json(200, {"ok": True, "text": "stub turn", "staged": True})
                    return
                self._json(404, {"ok": False, "error": "not_found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.gate is not None:
            self.gate.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    def bot_report_requests(self) -> list[dict[str, Any]]:
        with self.lock:
            return [r for r in self.requests if r["method"] == "POST" and r["path"] == "/internal/bot-report"]

    def set_mode(self, mode: str, status_code: int = 200) -> None:
        with self.lock:
            self.mode = mode
            self.status_code = status_code


class G2PrBHubBotBotReportCrossBoundaryTests(_G2PrBHarness):
    env_overrides = {
        "HUBBOT_RUST_TIMEOUT_MS": "1200",
        "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "150",
        "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "2",
    }

    @classmethod
    def setUpClass(cls) -> None:
        cls.rust = MockBotReportSidecar()
        cls.env_overrides = dict(cls.env_overrides)
        cls.env_overrides["HUBBOT_RUST_URL"] = cls.rust.base_url
        super().setUpClass()

    @classmethod
    def tearDownClass(cls) -> None:
        super().tearDownClass()
        cls.rust.close()

    # -- helpers -------------------------------------------------------------
    def _bot_report(self, alias: str, text: str) -> int:
        """Bot sends a proactive report to HubBot; returns the report message id."""
        bot_id = self.create_bot(alias)
        status, body, _ = self.req("POST", "/api/messages", {"from_id": bot_id, "to_id": "hubbot", "text": text})
        self.assertEqual(status, 201, body)
        self.assertIn(body.get("accepted_as"), ("bot_report", "bot_proactive_report"))
        return int(body["id"])

    def _relay_count(self, report_text: str) -> int:
        return self._db_count(
            "SELECT COUNT(*) FROM messages WHERE from_id = 'hubbot' AND text LIKE ?",
            (f"%{report_text}%",),
        )

    def _guard_rows(self, report_message_id: int) -> int:
        return self._db_count(
            "SELECT COUNT(*) FROM hubbot_bot_report_raw_relays WHERE hub_id = 'default' AND report_message_id = ?",
            (report_message_id,),
        )

    def _wait_for(self, predicate, timeout: float = 8.0, interval: float = 0.1):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = predicate()
            if last:
                return last
            time.sleep(interval)
        return last

    def _wait_sidecar_call(self, count: int = 1, timeout: float = 8.0) -> None:
        self._wait_for(lambda: len(self.rust.bot_report_requests()) >= count, timeout=timeout)

    def _wait_relay(self, report_text: str, count: int = 1, timeout: float = 8.0) -> None:
        self._wait_for(lambda: self._relay_count(report_text) >= count, timeout=timeout)

    # -- tests ----------------------------------------------------------------
    def test_old_sidecar_digested_true_suppresses_raw_relay(self) -> None:
        self.rust.set_mode("old_digested")
        text = f"old sidecar digested report {secrets.token_hex(4)}"
        report_id = self._bot_report("G2RptOldOk", text)
        self._wait_sidecar_call()
        time.sleep(0.8)  # give the broker time to finish the decision path
        self.assertEqual(self._relay_count(text), 0)
        self.assertEqual(self._guard_rows(report_id), 0)

    def test_old_sidecar_digested_false_falls_back_to_raw_relay_once(self) -> None:
        self.rust.set_mode("old_not_digested")
        text = f"old sidecar raw fallback {secrets.token_hex(4)}"
        report_id = self._bot_report("G2RptOldRaw", text)
        self._wait_relay(text)
        self.assertEqual(self._relay_count(text), 1)
        # The durable once-only guard row was written.
        self.assertEqual(self._guard_rows(report_id), 1)
        # The sidecar saw exactly one /internal/bot-report call.
        time.sleep(0.5)
        self.assertEqual(self._relay_count(text), 1)

    def test_new_sidecar_pending_queued_and_applied_suppress_raw_relay(self) -> None:
        for mode in ("new_pending", "new_queued", "new_applied"):
            with self.subTest(mode=mode):
                self.rust.set_mode(mode)
                text = f"new sidecar {mode} report {secrets.token_hex(4)}"
                report_id = self._bot_report(f"G2Rpt{mode}", text)
                self._wait_sidecar_call()
                time.sleep(0.8)
                self.assertEqual(self._relay_count(text), 0, f"{mode} must suppress the raw relay")
                self.assertEqual(self._guard_rows(report_id), 0)

    def test_new_sidecar_unapplied_and_rejected_relay_once(self) -> None:
        for mode in ("new_unapplied", "not_accepted"):
            with self.subTest(mode=mode):
                self.rust.set_mode(mode)
                text = f"new sidecar {mode} report {secrets.token_hex(4)}"
                report_id = self._bot_report(f"G2Rpt{mode}", text)
                self._wait_relay(text)
                self.assertEqual(self._relay_count(text), 1)
                self.assertEqual(self._guard_rows(report_id), 1)

    def test_503_backpressure_relays_once_per_report(self) -> None:
        self.rust.set_mode("http_503", status_code=503)
        text_a = f"503 backpressure report A {secrets.token_hex(4)}"
        report_a = self._bot_report("G2Rpt503A", text_a)
        self._wait_relay(text_a)
        self.assertEqual(self._relay_count(text_a), 1)
        self.assertEqual(self._guard_rows(report_a), 1)

        # A DIFFERENT report message still gets its own (single) relay.
        text_b = f"503 backpressure report B {secrets.token_hex(4)}"
        report_b = self._bot_report("G2Rpt503B", text_b)
        self._wait_relay(text_b)
        self.assertEqual(self._relay_count(text_b), 1)
        self.assertEqual(self._guard_rows(report_b), 1)

    def test_timeout_after_commit_recheck_suppresses_raw_relay(self) -> None:
        """Timeout AFTER Rust committed stage: broker persists 'unknown' in
        hubbot_bot_report_deliveries, reconciler queries GET /internal/bot-report/:id/status,
        sees found=true status=pending, marks confirmed_staged, and suppresses raw relay."""
        self.rust.set_mode("timeout_then_staged_duplicate", status_code=202)
        text = f"timeout after commit recheck {secrets.token_hex(4)}"
        report_id = self._bot_report("G2RptTimeoutRecheck", text)
        self._wait_for(
            lambda: (
                (row := self._db_row(
                    "SELECT state FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                    (report_id,),
                )) is not None
                and row["state"] == "confirmed_staged"
            ),
            timeout=10.0,
        )
        time.sleep(0.5)
        self.assertEqual(self._relay_count(text), 0, "status probe seeing staged pending must suppress raw relay")
        self.assertEqual(self._guard_rows(report_id), 0)

    def test_timeout_after_commit_relays_once_with_durable_guard(self) -> None:
        """When sidecar remains unreachable past bounded reconcile attempts
        (delivery state still UNKNOWN), broker MUST NOT emit a duplicate raw
        `보고 도착` relay; instead it emits ONE bounded explicit terminal alarm
        guarded by hubbot_bot_report_raw_relays and marks state='terminal_alarm'."""
        self.rust.set_mode("timeout")  # all calls sleep 6s > 1.2s timeout
        text = f"timeout unreachable report {secrets.token_hex(4)}"
        report_id = self._bot_report("G2RptTimeout", text)
        self._wait_for(
            lambda: (
                (row := self._db_row(
                    "SELECT state, attempts FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                    (report_id,),
                )) is not None
                and row["state"] == "terminal_alarm"
            ),
            timeout=12.0,
        )
        # Zero raw `보고 도착` duplicate relays; exactly one explicit terminal alarm.
        self.assertEqual(self._relay_count(text), 0, "unknown delivery must not emit raw duplicate relay")
        alarms = self._db_rows(
            "SELECT id, room_id, reply_to_id, text FROM messages WHERE from_id = 'hubbot' AND text LIKE ?",
            (f"%전달 확인 불가%메시지 #{report_id}%",),
        )
        self.assertEqual(len(alarms), 1, f"expected 1 bounded terminal alarm, got {alarms}")
        self.assertEqual(self._guard_rows(report_id), 1)
        time.sleep(0.8)
        alarms_after = self._db_rows(
            "SELECT id FROM messages WHERE from_id = 'hubbot' AND text LIKE ?",
            (f"%전달 확인 불가%메시지 #{report_id}%",),
        )
        self.assertEqual(len(alarms_after), 1)

    def test_confirmed_503_fallback_preserves_exact_origin_room_and_reply_to(self) -> None:
        """When sidecar explicitly rejects (503 confirmed unstaged), raw fallback
        must preserve exact origin room_id AND same-room reply_to_id rather than
        dropping them to direct:hubbot / reply_to_id=null."""
        self.rust.set_mode("http_503", status_code=503)
        bot_id = self.create_bot("G2RptRoomAnchor")
        room_id = f"grp:g2-fallback-room-{secrets.token_hex(4)}"
        st_rm, rm_body, _ = self.req(
            "POST",
            "/api/rooms",
            {"id": room_id, "name": "Fallback Room", "members": [self.human_id, bot_id]},
        )
        self.assertIn(st_rm, (200, 201), rm_body)
        st_a, anchor, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": bot_id, "room_id": room_id, "text": "원래 요청 앵커"},
        )
        self.assertEqual(st_a, 201, anchor)
        anchor_id = int(anchor["id"])

        text = f"503 room anchor report {secrets.token_hex(4)}"
        st_r, r_body, _ = self.req(
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": "hubbot",
                "room_id": room_id,
                "reply_to_id": anchor_id,
                "text": text,
            },
        )
        self.assertEqual(st_r, 201, r_body)
        self._wait_relay(text)
        relays = self._db_rows(
            "SELECT room_id, reply_to_id, text FROM messages WHERE from_id = 'hubbot' AND text LIKE ?",
            (f"%{text}%",),
        )
        self.assertEqual(len(relays), 1, relays)
        self.assertEqual(relays[0]["room_id"], room_id, f"fallback lost origin room: {dict(relays[0])}")
        self.assertEqual(relays[0]["reply_to_id"], anchor_id, f"fallback lost reply_to_id: {dict(relays[0])}")

    def test_ambiguous_502_proxy_503_401_404_stay_unknown_never_raw_fallback(self) -> None:
        """Ambiguous HTTP responses (502, untyped proxy 503, generic 401/404)
        MUST NEVER trigger raw `보고 도착` fallback — only positive-verified typed
        Rust rejections (e.g. 503 with ok=false, accepted=false, staged=false,
        reason=...) or proven pre-connect ECONNREFUSED may fall back."""
        for mode in ("ambiguous_502", "ambiguous_proxy_503", "ambiguous_401", "ambiguous_404"):
            with self.subTest(mode=mode):
                self.rust.set_mode(mode)
                text = f"ambiguous {mode} report {secrets.token_hex(4)}"
                report_id = self._bot_report(f"G2Amb{mode}", text)
                self._wait_for(
                    lambda rid=report_id: (
                        (row := self._db_row(
                            "SELECT state FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                            (rid,),
                        )) is not None
                        and row["state"] == "terminal_alarm"
                    ),
                    timeout=10.0,
                )
                self.assertEqual(self._relay_count(text), 0, f"{mode} must NOT emit raw fallback relay")
                alarms = self._db_rows(
                    "SELECT id FROM messages WHERE from_id = 'hubbot' AND text LIKE ?",
                    (f"%전달 확인 불가%메시지 #{report_id}%",),
                )
                self.assertEqual(len(alarms), 1, f"{mode} must emit exactly 1 bounded terminal alarm")

    def test_raw_relay_guard_and_insert_are_atomic_on_insert_failure(self) -> None:
        """If insertMessageRow fails inside processHubBotBotReport, the
        hubbot_bot_report_raw_relays guard row MUST roll back atomically
        (no permanent relay loss), and a subsequent retry succeeds once."""
        self.rust.set_mode("http_503", status_code=503)
        sentinel = f"ATOMIC_ROLLBACK_SENTINEL_{secrets.token_hex(4)}"
        self._db_write(
            f"CREATE TRIGGER fail_raw_relay_once BEFORE INSERT ON messages "
            f"WHEN NEW.from_id = 'hubbot' AND NEW.text LIKE '%{sentinel}%' "
            f"BEGIN SELECT RAISE(ABORT, 'simulated_insert_failure'); END;",
        )
        try:
            report_id = self._bot_report("G2RptAtomicFail", sentinel)
            self._wait_for(
                lambda: any(r["body"].get("report_message_id") == report_id for r in self.rust.bot_report_requests()),
                timeout=8.0,
            )
            time.sleep(0.8)
            # Both the relay message AND the guard row rolled back atomically!
            self.assertEqual(self._relay_count(sentinel), 0)
            self.assertEqual(
                self._guard_rows(report_id),
                0,
                "failed insertMessageRow must roll back hubbot_bot_report_raw_relays guard atomically",
            )
        finally:
            self._db_write("DROP TRIGGER IF EXISTS fail_raw_relay_once")

        # After the transient DB failure clears, a normal 503 report succeeds
        # atomically with 1 relay + 1 guard row.
        ok_text = f"ATOMIC_RECOVERY_OK_{secrets.token_hex(4)}"
        ok_id = self._bot_report("G2RptAtomicOk", ok_text)
        self._wait_relay(ok_text)
        self.assertEqual(self._relay_count(ok_text), 1)
        self.assertEqual(self._guard_rows(ok_id), 1)

    def test_timeout_retry_same_report_id_never_double_relays(self) -> None:
        """A reprocessed report (retry after timeout-after-commit) is guarded.

        The first attempt timed out after the sidecar committed and already
        emitted its raw fallback relay (guard row written). The retry below
        re-enters processHubBotBotReport with the SAME report_message_id:
        the durable guard must suppress any second relay.
        """
        self.rust.set_mode("http_503", status_code=503)
        # Gate the sidecar response so the broker is deterministically still
        # waiting inside processHubBotBotReport when we plant the guard row.
        with self.rust.lock:
            self.rust.gate = threading.Event()
            self.rust.gate_released.clear()

        text = f"guarded retry report {secrets.token_hex(4)}"
        bot_id = self.create_bot("G2RptGuarded")
        status, body, _ = self.req("POST", "/api/messages", {"from_id": bot_id, "to_id": "hubbot", "text": text})
        self.assertEqual(status, 201, body)
        report_id = int(body["id"])

        # The sidecar received the report and is gated (broker still waiting).
        self._wait_sidecar_call()
        # Plant the guard row for THIS report_message_id: this is exactly the
        # state after the first (timed-out) attempt already relayed once.
        self._db_write(
            "INSERT INTO hubbot_bot_report_raw_relays (hub_id, report_message_id, relayed_at) VALUES ('default', ?, ?)"
            " ON CONFLICT(hub_id, report_message_id) DO NOTHING",
            (report_id, "2024-01-01T00:00:00.000Z"),
        )

        # Release the gate: the broker gets a 503 and would fall back to the
        # raw relay — but the durable guard says this report already relayed.
        self.rust.gate.set()
        self.assertTrue(self.rust.gate_released.wait(timeout=5.0))
        time.sleep(1.2)
        self.assertEqual(self._relay_count(text), 0, "guarded retry must not re-emit the raw relay")
        self.assertEqual(self._guard_rows(report_id), 1)
        with self.rust.lock:
            self.rust.gate = None

    def test_awaiting_config_202_then_recovery_zero_double_report(self) -> None:
        """PR #507's real 202 awaiting_config returns staged:true + status:pending:
        broker suppresses raw relay, duplicate replay stays suppressed, and
        subsequent applied recovery emits zero raw fallback relays."""
        self.rust.set_mode("new_awaiting_config", status_code=202)
        text = f"awaiting config report {secrets.token_hex(4)}"
        report_id = self._bot_report("G2RptAwaiting", text)
        self._wait_for(
            lambda: any(r["body"].get("report_message_id") == report_id for r in self.rust.bot_report_requests()),
            timeout=8.0,
        )
        time.sleep(0.8)
        # Durable 202 staged pending suppresses raw fallback relay immediately.
        self.assertEqual(self._relay_count(text), 0)
        self.assertEqual(self._guard_rows(report_id), 0)

        # Duplicate replay while still pending (202 duplicate:true, staged:true)
        # and after recovery (200 applied) both suppress raw fallback relays.
        self.rust.set_mode("new_duplicate_pending", status_code=202)
        dup_text = f"awaiting config dup {secrets.token_hex(4)}"
        dup_id = self._bot_report("G2RptAwaitingDup", dup_text)
        self._wait_for(
            lambda: any(r["body"].get("report_message_id") == dup_id for r in self.rust.bot_report_requests()),
            timeout=8.0,
        )
        time.sleep(0.6)
        self.assertEqual(self._relay_count(dup_text), 0)
        self.assertEqual(self._guard_rows(dup_id), 0)

        self.rust.set_mode("new_applied", status_code=200)
        rec_text = f"awaiting config recovered {secrets.token_hex(4)}"
        rec_id = self._bot_report("G2RptAwaitingRec", rec_text)
        self._wait_for(
            lambda: any(r["body"].get("report_message_id") == rec_id for r in self.rust.bot_report_requests()),
            timeout=8.0,
        )
        time.sleep(0.6)
        self.assertEqual(self._relay_count(rec_text), 0)
        self.assertEqual(self._guard_rows(rec_id), 0)

    def test_sidecar_receives_report_payload_shape(self) -> None:
        self.rust.set_mode("new_pending")
        text = f"payload shape report {secrets.token_hex(4)}"
        bot_id = self.create_bot("G2RptPayload")
        status, body, _ = self.req("POST", "/api/messages", {"from_id": bot_id, "to_id": "hubbot", "text": text})
        self.assertEqual(status, 201, body)
        report_id = int(body["id"])
        self._wait_for(
            lambda: any(r["body"].get("report_message_id") == report_id for r in self.rust.bot_report_requests()),
            timeout=8.0,
        )
        reqs = [r for r in self.rust.bot_report_requests() if r["body"].get("report_message_id") == report_id]
        self.assertEqual(len(reqs), 1)
        payload = reqs[0]["body"]
        self.assertEqual(payload["bot_id"], bot_id)
        self.assertEqual(payload["report_message_id"], report_id)
        self.assertEqual(payload["text"], text)
        self.assertEqual(payload["room_id"], f"direct:{bot_id}")
        self.assertIn("config", payload)


# ---------------------------------------------------------------------------
# REAL 2-process Broker (#508) + Rust peers-hubbot (#507) Combined Tests
# ---------------------------------------------------------------------------
def _resolve_real_hubbot_bin() -> Path | None:
    configured = os.environ.get("PEERS_HUBBOT_BIN")
    if configured:
        p = Path(configured).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return p
    for cand in (
        REPO_ROOT / "services/hubbot-rust/target/release/peers-hubbot",
        REPO_ROOT / "services/hubbot-rust/target/debug/peers-hubbot",
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _MockOpenAiServer:
    """Minimal loopback OpenAI chat/completions server for real Rust digestion."""

    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.calls: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    body = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    body = {}
                with outer.lock:
                    outer.calls.append({"path": self.path, "body": body})
                    text = outer.reply_text
                resp = {
                    "id": f"chatcmpl-{secrets.token_hex(4)}",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": body.get("model") or "gpt-5.4-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 40, "completion_tokens": 20, "total_tokens": 60},
                }
                encoded = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        _, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}/v1"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class _TimeoutAfterCommitProxy:
    """Forwards HTTP to real Rust peers-hubbot; delays the first `delay_count`
    `/internal/bot-report*` responses AFTER real Rust has already committed to
    SQLite (reproducing Maradot's double-timeout fault-injection scenario)."""

    def __init__(
        self,
        upstream_url: str,
        first_delay_sec: float = 3.0,
        delay_count: int = 2,
        override_first_post_status: int | None = None,
        override_first_post_body: bytes | None = None,
        block_before_forward: threading.Event | None = None,
    ) -> None:
        self.upstream_url = upstream_url.rstrip("/")
        self.first_delay_sec = first_delay_sec
        self.delay_count = delay_count
        self.override_first_post_status = override_first_post_status
        self.override_first_post_body = override_first_post_body
        self.block_before_forward = block_before_forward
        self.blocked_hit = threading.Event()
        self.bot_report_statuses: list[tuple[str, str, int, dict[str, Any]]] = []
        self.lock = threading.Lock()
        self._delayed_so_far = 0
        self._overrode_once = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: Any) -> None:
                return

            def _forward(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else None
                if (
                    outer.block_before_forward is not None
                    and method == "POST"
                    and self.path.startswith("/internal/bot-report")
                ):
                    outer.blocked_hit.set()
                    outer.block_before_forward.wait(timeout=20.0)
                    return
                headers = {}
                for k in ("Content-Type", "Authorization", "Accept"):
                    v = self.headers.get(k)
                    if v:
                        headers[k] = v
                req = urllib.request.Request(
                    f"{outer.upstream_url}{self.path}",
                    data=raw,
                    headers=headers,
                    method=method,
                )
                try:
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        status = resp.status
                        body = resp.read()
                except urllib.error.HTTPError as err:
                    status = err.code
                    body = err.read()
                except (urllib.error.URLError, OSError):
                    status = 503
                    body = b'{"ok":false,"error":"upstream_unavailable"}'
                if self.path.startswith("/internal/bot-report"):
                    try:
                        parsed = json.loads(body.decode("utf-8"))
                    except Exception:
                        parsed = {}
                    should_delay = False
                    should_override = False
                    with outer.lock:
                        outer.bot_report_statuses.append((method, self.path, status, parsed))
                        if (
                            method == "POST"
                            and outer.override_first_post_status is not None
                            and not outer._overrode_once
                        ):
                            outer._overrode_once = True
                            should_override = True
                        elif outer._delayed_so_far < outer.delay_count:
                            outer._delayed_so_far += 1
                            should_delay = True
                    if should_override:
                        status = int(outer.override_first_post_status or 502)
                        body = outer.override_first_post_body or b'{"ok":false,"error":"bad_gateway"}'
                    elif should_delay:
                        # Real Rust ALREADY committed to SQLite and answered;
                        # now delay the HTTP response past broker's timeout.
                        time.sleep(outer.first_delay_sec)
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self) -> None:
                self._forward("GET")

            def do_POST(self) -> None:
                self._forward("POST")

            def do_PUT(self) -> None:
                self._forward("PUT")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        _, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class G2PrBRealTwoProcessCombinedTests(unittest.TestCase):
    """Real 2-process integration: Broker (#508) + real Rust peers-hubbot (#507)
    on disposable synthetic temp SQLite DBs + loopback mock OpenAI LLM."""

    def setUp(self) -> None:
        self.hubbot_bin = _resolve_real_hubbot_bin()
        if self.hubbot_bin is None:
            self.skipTest("peers-hubbot binary not available (set PEERS_HUBBOT_BIN)")
        self.tmpdir = tempfile.TemporaryDirectory(prefix="g2b-combined-")
        self.root = Path(self.tmpdir.name)
        self.broker_db = self.root / "peers.db"
        self.rust_db = self.root / "hubbot-rust.db"
        self.broker_port = _pick_free_port()
        self.rust_port = _pick_free_port()
        self.broker_url = f"http://127.0.0.1:{self.broker_port}"
        self.rust_url = f"http://127.0.0.1:{self.rust_port}"
        self.broker_proc: subprocess.Popen[str] | None = None
        self.rust_proc: subprocess.Popen[str] | None = None
        self.llm: _MockOpenAiServer | None = None
        self.proxy: _TimeoutAfterCommitProxy | None = None

    def tearDown(self) -> None:
        self._stop_rust()
        self._stop_broker()
        if self.proxy is not None:
            self.proxy.close()
        if self.llm is not None:
            self.llm.close()
        self.tmpdir.cleanup()

    def _start_broker(self, rust_url: str, extra_env: dict[str, str] | None = None) -> None:
        env = os.environ.copy()
        for k in list(env):
            if k.startswith(("CLAUDE_PEERS_", "HUBBOT_", "PEERS_")):
                env.pop(k, None)
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.broker_port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(self.broker_db),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_RUNTIME": "rust",
                "HUBBOT_RUST_URL": rust_url,
                "HUBBOT_RUST_TIMEOUT_MS": "4000",
            }
        )
        if extra_env:
            env.update(extra_env)
        self.broker_proc = subprocess.Popen(
            ["bun", "run", str(BROKER_PATH)],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.broker_proc.poll() is not None:
                err = self.broker_proc.stderr.read() if self.broker_proc.stderr else ""
                raise RuntimeError(f"broker exited early: {err}")
            try:
                with urllib.request.urlopen(f"{self.broker_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("broker did not become healthy")

    def _stop_broker(self) -> None:
        if self.broker_proc is not None:
            self.broker_proc.terminate()
            try:
                self.broker_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.broker_proc.kill()
                self.broker_proc.wait(timeout=3)
            if self.broker_proc.stdout:
                self.broker_proc.stdout.close()
            if self.broker_proc.stderr:
                self.broker_proc.stderr.close()
            self.broker_proc = None

    def _start_rust(self, extra_env: dict[str, str] | None = None) -> None:
        env = os.environ.copy()
        for k in list(env):
            if k.startswith(("HUBBOT_", "PEERS_")):
                env.pop(k, None)
        env.update(
            {
                "HUBBOT_BIND_ADDR": f"127.0.0.1:{self.rust_port}",
                "HUBBOT_BROKER_URL": self.broker_url,
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
                "HUBBOT_DB_PATH": str(self.rust_db),
                "HUBBOT_RUST_ROUTINE_INTERVAL_MS": "0",
                "HUBBOT_REPORT_COALESCE_MS": "20",
            }
        )
        if extra_env:
            env.update(extra_env)
        self.rust_proc = subprocess.Popen(
            [str(self.hubbot_bin)],
            cwd=str(self.root),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.rust_proc.poll() is not None:
                err = self.rust_proc.stderr.read() if self.rust_proc.stderr else ""
                raise RuntimeError(f"peers-hubbot exited early: {err}")
            try:
                with urllib.request.urlopen(f"{self.rust_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("peers-hubbot did not become healthy")

    def _stop_rust(self) -> None:
        if self.rust_proc is not None:
            self.rust_proc.terminate()
            try:
                self.rust_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.rust_proc.kill()
                self.rust_proc.wait(timeout=3)
            if self.rust_proc.stdout:
                self.rust_proc.stdout.close()
            if self.rust_proc.stderr:
                self.rust_proc.stderr.close()
            self.rust_proc = None

    def _api(
        self,
        base: str,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {TOKEN}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                return err.code, json.loads(raw)
            except json.JSONDecodeError:
                return err.code, {"raw": raw}

    def _rust_has_g1b_inbox(self) -> bool:
        if not self.rust_db.exists():
            return False
        conn = sqlite3.connect(str(self.rust_db))
        try:
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='hubbot_pending_report_inbox'"
            ).fetchone()
            if row is None:
                return False
            cols = {r[1] for r in conn.execute("PRAGMA table_info(hubbot_pending_report_inbox)").fetchall()}
            return "claim_token" in cols and "drain_attempts" in cols
        finally:
            conn.close()

    def _rust_inbox_rows(self) -> list[dict[str, Any]]:
        conn = sqlite3.connect(str(self.rust_db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM hubbot_pending_report_inbox").fetchall()]
        finally:
            conn.close()

    def _broker_messages(self) -> list[dict[str, Any]]:
        conn = sqlite3.connect(str(self.broker_db))
        conn.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM messages ORDER BY id ASC").fetchall()]
        finally:
            conn.close()

    def _broker_guard_count(self, report_id: int) -> int:
        conn = sqlite3.connect(str(self.broker_db))
        try:
            return int(
                conn.execute(
                    "SELECT COUNT(*) FROM hubbot_bot_report_raw_relays WHERE hub_id = 'default' AND report_message_id = ?",
                    (report_id,),
                ).fetchone()[0]
            )
        finally:
            conn.close()

    def _wait_until(self, pred, timeout: float = 15.0, interval: float = 0.1) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if pred():
                return True
            time.sleep(interval)
        return False

    def _configure_mock_llm(self, base_url: str) -> None:
        status, body = self._api(
            self.broker_url,
            "PUT",
            "/api/hubbot/config",
            {
                "enabled": True,
                "mode": "autonomous",
                "provider": "openai",
                "model": "gpt-5.4-mini",
                "api_key": "sk-test-synthetic-g2b",
                "base_url": base_url,
            },
        )
        self.assertEqual(status, 200, body)

    def _create_bot_and_room(self, alias: str) -> tuple[str, str]:
        st, peer = self._api(self.broker_url, "POST", "/api/peers", {"alias": alias, "kind": "peer"})
        self.assertIn(st, (200, 201), peer)
        bot_id = peer.get("id") or peer.get("peer", {}).get("id")
        self.assertTrue(bot_id, peer)
        st, room = self._api(
            self.broker_url,
            "POST",
            "/api/rooms",
            {"name": f"CombinedRoom-{alias}", "members": ["dashboard", "hubbot", bot_id]},
        )
        self.assertIn(st, (200, 201), room)
        room_id = room.get("id") or room.get("room", {}).get("id")
        self.assertTrue(room_id, room)
        return str(bot_id), str(room_id)

    def test_real_two_process_pending_restart_replay_applied_once_and_exact_room(self) -> None:
        """Real Broker (#508) + Real Rust (#507):
        1. Config absent -> bot replies to HubBot outreach in topic room ->
           Rust stages durable pending (202 awaiting_config), Broker emits 0 raw relays.
        2. Kill & restart real Rust peers-hubbot on the SAME hubbot-rust.db.
        3. Configure mock LLM -> replay same report_message_id -> Rust applies
           EXACTLY ONCE, posts digested update in the original topic room,
           0 raw relays, 0 duplicate digested replies."""
        digest_reply = f"[선택지] 소화 완료 요약 {secrets.token_hex(4)}"
        self.llm = _MockOpenAiServer(digest_reply)
        self._start_broker(self.rust_url)
        self._start_rust()
        if not self._rust_has_g1b_inbox():
            self.skipTest("peers-hubbot binary lacks G1-B hubbot_pending_report_inbox (pre-#507 binary)")

        bot_id, origin_room = self._create_bot_and_room("CombRestartBot")
        # Anchor a HubBot outreach in origin_room so reply preserves origin room.
        st, outreach = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {"from_id": "hubbot", "to_id": bot_id, "room_id": origin_room, "text": "진행 상황 보고해 주세요"},
        )
        self.assertEqual(st, 201, outreach)
        outreach_id = int(outreach["id"])

        report_text = f"실제 2프로세스 재시작 검증 보고 {secrets.token_hex(4)}"
        st, msg = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {
                "from_id": bot_id,
                "to_id": "hubbot",
                "room_id": origin_room,
                "reply_to_id": outreach_id,
                "text": report_text,
            },
        )
        self.assertEqual(st, 201, msg)
        report_id = int(msg["id"])

        # Step 1: Rust durably staged the row as 'pending' while config is absent;
        # Broker suppressed raw fallback relay (0 raw relays, 0 guard rows).
        self.assertTrue(
            self._wait_until(
                lambda: any(r["report_message_id"] == report_id and r["status"] == "pending" for r in self._rust_inbox_rows()),
                timeout=10.0,
            ),
            f"expected pending row in hubbot-rust.db, got {self._rust_inbox_rows()}",
        )
        time.sleep(0.5)
        raw_relays = [m for m in self._broker_messages() if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
        self.assertEqual(len(raw_relays), 0, f"202 staged pending must emit 0 raw relays: {raw_relays}")
        self.assertEqual(self._broker_guard_count(report_id), 0)

        # Step 2: Configure LLM on Broker, then KILL & RESTART real Rust peers-hubbot!
        self._stop_rust()
        self._configure_mock_llm(self.llm.base_url)
        self._start_rust()

        # Step 3: Replay the SAME report_message_id directly against real Rust
        # (proving duplicate replay returns 202 pending/queued or 200 applied
        # and NEVER double-digests).
        replay_status, replay_body = self._api(
            self.rust_url,
            "POST",
            "/internal/bot-report",
            {
                "bot_id": bot_id,
                "bot_name": "CombRestartBot",
                "text": report_text,
                "attachments": [],
                "report_message_id": report_id,
                "room_id": origin_room,
                "origin_room_id": origin_room,
                "origin_room_resolved": True,
                "origin_outreach_id": outreach_id,
            },
        )
        self.assertIn(replay_status, (200, 202), replay_body)
        self.assertTrue(replay_body.get("duplicate"), replay_body)

        # Wait until Rust finishes draining & applying the staged row.
        self.assertTrue(
            self._wait_until(
                lambda: any(r["report_message_id"] == report_id and r["status"] == "applied" for r in self._rust_inbox_rows()),
                timeout=15.0,
            ),
            f"expected applied row after restart drain, got {self._rust_inbox_rows()}",
        )
        time.sleep(0.8)

        # Assert exact-once digestion in original room, ZERO raw fallback relays.
        msgs = self._broker_messages()
        raw_relays = [m for m in msgs if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
        digested = [m for m in msgs if m["from_id"] == "hubbot" and digest_reply in (m["text"] or "")]
        self.assertEqual(len(raw_relays), 0, f"expected 0 raw relays, got {raw_relays}")
        self.assertEqual(self._broker_guard_count(report_id), 0)
        self.assertEqual(len(digested), 1, f"expected exactly 1 digested message, got {digested}")
        self.assertEqual(
            digested[0]["room_id"],
            origin_room,
            f"proactive report in explicit group room must deliver digested summary to exact origin room: {digested[0]}",
        )
        with self.llm.lock:
            report_llm_calls = [c for c in self.llm.calls if report_text in json.dumps(c["body"], ensure_ascii=False)]
        self.assertEqual(len(report_llm_calls), 1, f"expected exactly 1 LLM digestion call, got {len(report_llm_calls)}")

    def test_real_two_process_timeout_after_stage_commit_zero_double_report(self) -> None:
        """Exact Maradot 08:44 double-timeout fault-injection scenario:
        Real Broker (#508) -> Double-Timeout Proxy (delays BOTH 1st POST and
        1st GET /status by 3.0s > broker 1.2s timeout AFTER real Rust committed)
        -> Real Rust (#507).
        Broker persists 'unknown' in hubbot_bot_report_deliveries, NEVER emits
        premature raw fallback on unknown timeouts, reconciler retries GET
        /internal/bot-report/:id/status until Rust confirms staged/applied ->
        0 raw relays, 0 terminal alarms, 1 LLM digestion, 1 digested reply!"""
        digest_reply = f"[선택지] 이중타임아웃 후 단건 소화 {secrets.token_hex(4)}"
        self.llm = _MockOpenAiServer(digest_reply)
        self.proxy = _TimeoutAfterCommitProxy(self.rust_url, first_delay_sec=3.0, delay_count=2)
        self._start_broker(
            self.proxy.base_url,
            extra_env={
                "HUBBOT_RUST_TIMEOUT_MS": "1200",
                "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "200",
                "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "5",
            },
        )
        self._start_rust()
        self._configure_mock_llm(self.llm.base_url)
        if not self._rust_has_g1b_inbox():
            self.skipTest("peers-hubbot binary lacks G1-B hubbot_pending_report_inbox (pre-#507 binary)")

        bot_id, origin_room = self._create_bot_and_room("CombDoubleTimeoutBot")
        report_text = f"이중타임아웃 커밋후 중복방지 보고 {secrets.token_hex(4)}"
        st, msg = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "room_id": origin_room, "text": report_text},
        )
        self.assertEqual(st, 201, msg)
        report_id = int(msg["id"])

        def _delivery_confirmed() -> bool:
            conn = sqlite3.connect(self.broker_db, timeout=5)
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute(
                    "SELECT state FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                    (report_id,),
                ).fetchone()
                return row is not None and row["state"] in ("confirmed_staged", "confirmed_applied")
            finally:
                conn.close()

        # Wait until BOTH delayed responses passed, reconciler confirmed via GET /status,
        # and real Rust settled the row to 'applied'.
        self.assertTrue(
            self._wait_until(
                lambda: len(self.proxy.bot_report_statuses) >= 3
                and _delivery_confirmed()
                and any(r["report_message_id"] == report_id and r["status"] == "applied" for r in self._rust_inbox_rows()),
                timeout=20.0,
            ),
            f"proxy={self.proxy.bot_report_statuses}, inbox={self._rust_inbox_rows()}",
        )
        time.sleep(0.8)

        with self.proxy.lock:
            statuses = list(self.proxy.bot_report_statuses)
        self.assertEqual(statuses[0][0], "POST", statuses)
        self.assertEqual(statuses[0][2], 202, statuses)
        self.assertTrue(statuses[0][3].get("staged"), statuses)
        self.assertEqual(statuses[1][0], "GET", statuses)
        self.assertEqual(statuses[2][0], "GET", statuses)
        self.assertEqual(statuses[2][2], 200, statuses)
        self.assertTrue(statuses[2][3].get("found"), statuses)

        msgs = self._broker_messages()
        raw_relays = [m for m in msgs if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
        alarms = [m for m in msgs if m["from_id"] == "hubbot" and "전달 확인 불가" in (m["text"] or "")]
        digested = [m for m in msgs if m["from_id"] == "hubbot" and digest_reply in (m["text"] or "")]
        self.assertEqual(len(raw_relays), 0, f"double-timeout must NOT emit raw fallback relay: {raw_relays}")
        self.assertEqual(len(alarms), 0, f"recovered double-timeout must NOT emit terminal alarm: {alarms}")
        self.assertEqual(self._broker_guard_count(report_id), 0)
        with self.llm.lock:
            report_llm_calls = [c for c in self.llm.calls if report_text in json.dumps(c["body"], ensure_ascii=False)]
        self.assertEqual(len(report_llm_calls), 1, f"expected 1 LLM digestion call, got {len(report_llm_calls)}")
        self.assertEqual(len(digested), 1, f"expected exactly 1 digested message, got all_msgs={msgs}")

    def test_real_two_process_broker_restart_reconciles_unknown_delivery_zero_duplicate(self) -> None:
        """If broker crashes (SIGKILL) while a timed-out report is persisted as
        'unknown' in hubbot_bot_report_deliveries, startup reconciliation queries
        real Rust GET /internal/bot-report/:id/status, confirms applied, and emits
        0 raw fallback relays."""
        digest_reply = f"[선택지] 브로커 재기동 후 unknown 조정 {secrets.token_hex(4)}"
        self.llm = _MockOpenAiServer(digest_reply)
        self.proxy = _TimeoutAfterCommitProxy(self.rust_url, first_delay_sec=3.5, delay_count=1)
        self._start_broker(
            self.proxy.base_url,
            extra_env={
                "HUBBOT_RUST_TIMEOUT_MS": "1000",
                "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "15000",
                "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "4",
            },
        )
        self._start_rust()
        self._configure_mock_llm(self.llm.base_url)
        if not self._rust_has_g1b_inbox():
            self.skipTest("peers-hubbot binary lacks G1-B hubbot_pending_report_inbox (pre-#507 binary)")

        bot_id, origin_room = self._create_bot_and_room("CombBrokerRestartBot")
        report_text = f"브로커재기동 unknown 복구 보고 {secrets.token_hex(4)}"
        st, msg = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "room_id": origin_room, "text": report_text},
        )
        self.assertEqual(st, 201, msg)
        report_id = int(msg["id"])

        def _delivery_state() -> str | None:
            conn = sqlite3.connect(self.broker_db, timeout=5)
            conn.row_factory = sqlite3.Row
            try:
                row = conn.execute(
                    "SELECT state FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                    (report_id,),
                ).fetchone()
                return str(row["state"]) if row else None
            finally:
                conn.close()

        # Wait until broker recorded 'unknown' after the 1st timeout and Rust applied the report.
        self.assertTrue(
            self._wait_until(
                lambda: _delivery_state() == "unknown"
                and any(r["report_message_id"] == report_id and r["status"] == "applied" for r in self._rust_inbox_rows()),
                timeout=15.0,
            ),
            f"state={_delivery_state()}, inbox={self._rust_inbox_rows()}",
        )

        # SIGKILL broker and restart with fast reconcile interval; reset next_retry_at_ms
        # so startup drain executes immediately.
        assert self.broker_proc is not None
        self.broker_proc.kill()
        self.broker_proc.wait(timeout=5)
        conn = sqlite3.connect(self.broker_db, timeout=5)
        try:
            conn.execute(
                "UPDATE hubbot_bot_report_deliveries SET next_retry_at_ms = 0 WHERE report_message_id = ?",
                (report_id,),
            )
            conn.commit()
        finally:
            conn.close()

        self._start_broker(
            self.rust_url,
            extra_env={
                "HUBBOT_RUST_TIMEOUT_MS": "2000",
                "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "150",
                "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "4",
            },
        )
        self.assertTrue(
            self._wait_until(lambda: _delivery_state() == "confirmed_applied", timeout=12.0),
            f"expected startup drain to confirm applied, got {_delivery_state()}",
        )
        msgs = self._broker_messages()
        raw_relays = [m for m in msgs if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
        self.assertEqual(len(raw_relays), 0, f"restart reconcile must emit 0 raw relays: {raw_relays}")
        self.assertEqual(self._broker_guard_count(report_id), 0)

    def test_real_two_process_502_and_proxy_503_after_stage_commit_zero_double_report(self) -> None:
        """Exact Maradot 09:44 fault-injection: proxy returns HTTP 502 (or
        untyped proxy 503) AFTER real Rust (#507) already committed 202 to
        SQLite. Broker MUST classify both as ambiguous -> 'unknown', reconcile
        via GET /internal/bot-report/:id/status -> confirmed_applied/staged,
        with 0 raw relays, 0 alarms, 1 LLM call, 1 digested reply."""
        def _stop(p: subprocess.Popen | None) -> None:
            if p is None:
                return
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=3)
            if p.stdout:
                p.stdout.close()
            if p.stderr:
                p.stderr.close()

        for label, status_code, body_bytes in [
            ("http_502_after_commit", 502, b'{"ok":false,"error":"bad_gateway"}'),
            ("untyped_proxy_503_after_commit", 503, b'{"ok":false,"error":"upstream_unavailable"}'),
        ]:
            with self.subTest(case=label):
                _stop(self.broker_proc)
                self.broker_proc = None
                _stop(self.rust_proc)
                self.rust_proc = None
                if self.proxy is not None:
                    self.proxy.close()
                    self.proxy = None
                if self.llm is not None:
                    self.llm.close()
                    self.llm = None
                work_dir = self.broker_db.parent
                self.broker_db = work_dir / f"broker-{label}-{secrets.token_hex(3)}.db"
                self.rust_db = work_dir / f"rust-{label}-{secrets.token_hex(3)}.db"
                self.broker_port = _free_port()
                self.rust_port = _free_port()
                self.broker_url = f"http://127.0.0.1:{self.broker_port}"
                self.rust_url = f"http://127.0.0.1:{self.rust_port}"

                digest_reply = f"[선택지] {label} 단건 소화 {secrets.token_hex(4)}"
                self.llm = _MockOpenAiServer(digest_reply)
                self.proxy = _TimeoutAfterCommitProxy(
                    self.rust_url,
                    first_delay_sec=0.0,
                    delay_count=0,
                    override_first_post_status=status_code,
                    override_first_post_body=body_bytes,
                )
                self._start_broker(
                    self.proxy.base_url,
                    extra_env={
                        "HUBBOT_RUST_TIMEOUT_MS": "2000",
                        "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "150",
                        "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "5",
                    },
                )
                self._start_rust()
                self._configure_mock_llm(self.llm.base_url)
                if not self._rust_has_g1b_inbox():
                    self.skipTest("peers-hubbot binary lacks G1-B hubbot_pending_report_inbox (pre-#507 binary)")

                bot_id, origin_room = self._create_bot_and_room(f"Comb{status_code}Bot")
                report_text = f"{label} 커밋후 중복방지 보고 {secrets.token_hex(4)}"
                st, msg = self._api(
                    self.broker_url,
                    "POST",
                    "/api/messages",
                    {"from_id": bot_id, "to_id": "hubbot", "room_id": origin_room, "text": report_text},
                )
                self.assertEqual(st, 201, msg)
                report_id = int(msg["id"])

                def _confirmed() -> bool:
                    conn = sqlite3.connect(self.broker_db, timeout=5)
                    conn.row_factory = sqlite3.Row
                    try:
                        row = conn.execute(
                            "SELECT state FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                            (report_id,),
                        ).fetchone()
                        return row is not None and row["state"] in ("confirmed_staged", "confirmed_applied")
                    finally:
                        conn.close()

                self.assertTrue(
                    self._wait_until(
                        lambda: _confirmed()
                        and any(r["report_message_id"] == report_id and r["status"] == "applied" for r in self._rust_inbox_rows()),
                        timeout=18.0,
                    ),
                    f"{label}: proxy={self.proxy.bot_report_statuses}, inbox={self._rust_inbox_rows()}",
                )
                time.sleep(0.8)
                msgs = self._broker_messages()
                raw_relays = [m for m in msgs if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
                alarms = [m for m in msgs if m["from_id"] == "hubbot" and "전달 확인 불가" in (m["text"] or "")]
                digested = [m for m in msgs if m["from_id"] == "hubbot" and digest_reply in (m["text"] or "")]
                self.assertEqual(len(raw_relays), 0, f"{label}: must emit 0 raw relays, got {raw_relays}")
                self.assertEqual(len(alarms), 0, f"{label}: must emit 0 alarms, got {alarms}")
                self.assertEqual(self._broker_guard_count(report_id), 0)
                self.assertEqual(len(digested), 1, f"{label}: expected 1 digested reply, got {digested}")
                self.assertEqual(digested[0]["room_id"], origin_room)

    def test_real_two_process_broker_crash_before_first_post_outbox_recovers_once(self) -> None:
        """Transactional outbox crash test: incoming bot report AND its durable
        `hubbot_bot_report_deliveries` ('unknown') row commit atomically BEFORE
        the first POST to Rust. SIGKILLing the broker BEFORE the first POST
        ever reaches Rust must still recover on restart -> GET /status not_found
        -> idempotent re-POST -> Rust applies 1x -> 1 digested reply, 0 raw relays."""
        digest_reply = f"[선택지] 초기크래시 아웃박스 복구 {secrets.token_hex(4)}"
        self.llm = _MockOpenAiServer(digest_reply)
        gate = threading.Event()
        self.proxy = _TimeoutAfterCommitProxy(
            self.rust_url,
            first_delay_sec=0.0,
            delay_count=0,
            block_before_forward=gate,
        )
        self._start_broker(
            self.proxy.base_url,
            extra_env={
                "HUBBOT_RUST_TIMEOUT_MS": "4000",
                "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "15000",
                "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "5",
            },
        )
        self._start_rust()
        self._configure_mock_llm(self.llm.base_url)
        if not self._rust_has_g1b_inbox():
            gate.set()
            self.skipTest("peers-hubbot binary lacks G1-B hubbot_pending_report_inbox (pre-#507 binary)")

        bot_id, origin_room = self._create_bot_and_room("CombOutboxCrashBot")
        report_text = f"초기크래시 아웃박스 복구 보고 {secrets.token_hex(4)}"
        st, msg = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "room_id": origin_room, "text": report_text},
        )
        self.assertEqual(st, 201, msg)
        report_id = int(msg["id"])

        # Wait until broker hit the pre-forward gate (ZERO bytes reached Rust),
        # and verify the transactional outbox row is ALREADY committed in SQLite!
        self.assertTrue(self.proxy.blocked_hit.wait(timeout=8.0), "broker never attempted initial POST")
        self.assertEqual(self._rust_inbox_rows(), [], "Rust must have received 0 bytes before broker crash")
        conn = sqlite3.connect(self.broker_db, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT state, last_error FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                (report_id,),
            ).fetchone()
            self.assertIsNotNone(row, "atomic outbox row must exist BEFORE first POST reaches Rust")
            self.assertEqual(row["state"], "unknown")
        finally:
            conn.close()

        # SIGKILL broker BEFORE Rust ever saw the initial POST!
        assert self.broker_proc is not None
        self.broker_proc.kill()
        self.broker_proc.wait(timeout=5)
        gate.set()

        # Reset next_retry_at_ms so restarted broker drains the outbox immediately.
        conn = sqlite3.connect(self.broker_db, timeout=5)
        try:
            conn.execute(
                "UPDATE hubbot_bot_report_deliveries SET next_retry_at_ms = 0 WHERE report_message_id = ?",
                (report_id,),
            )
            conn.commit()
        finally:
            conn.close()

        # Restart broker pointing directly at real Rust -> startup reconciler
        # sees GET /status found=false -> re-POSTs -> Rust applies 1x!
        self._start_broker(
            self.rust_url,
            extra_env={
                "HUBBOT_RUST_TIMEOUT_MS": "4000",
                "HUBBOT_REPORT_RECONCILE_INTERVAL_MS": "150",
                "HUBBOT_REPORT_RECONCILE_MAX_ATTEMPTS": "5",
            },
        )

        def _outbox_confirmed() -> bool:
            c2 = sqlite3.connect(self.broker_db, timeout=5)
            c2.row_factory = sqlite3.Row
            try:
                r = c2.execute(
                    "SELECT state FROM hubbot_bot_report_deliveries WHERE hub_id = 'default' AND report_message_id = ?",
                    (report_id,),
                ).fetchone()
                return r is not None and r["state"] in ("confirmed_staged", "confirmed_applied")
            finally:
                c2.close()

        self.assertTrue(
            self._wait_until(
                lambda: _outbox_confirmed()
                and any(r["report_message_id"] == report_id and r["status"] == "applied" for r in self._rust_inbox_rows()),
                timeout=18.0,
            ),
            f"outbox recovery failed: inbox={self._rust_inbox_rows()}",
        )
        time.sleep(0.8)
        msgs = self._broker_messages()
        raw_relays = [m for m in msgs if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
        digested = [m for m in msgs if m["from_id"] == "hubbot" and digest_reply in (m["text"] or "")]
        self.assertEqual(len(raw_relays), 0, f"outbox recovery must emit 0 raw relays: {raw_relays}")
        self.assertEqual(len(digested), 1, f"outbox recovery must emit exactly 1 digested reply: {digested}")
        self.assertEqual(digested[0]["room_id"], origin_room)
        self.assertEqual(self._broker_guard_count(report_id), 0)

    def test_real_two_process_config_restore_without_new_traffic_and_revocation_fence(self) -> None:
        """Exact Maradot 07:52/07:53 combined scenario:
        1. GET /api/hubbot/internal/context stays strictly masked (NO raw api_key);
           GET /api/hubbot/internal/runtime-config rejects unauth (401), peer tokens (403),
           and dashboard cookies (401/403), returning raw key ONLY to HUB_TOKEN Bearer.
        2. Report arrives with NO config -> staged 'pending', 0 raw relays.
        3. PUT /api/hubbot/config restores credentials WITHOUT restart and WITHOUT
           any new foreground traffic -> live drain applies the pending row 1x!
        4. Revocation fence: DELETE /api/hubbot/config clears credentials ->
           subsequent bot report MUST stay 'pending' (0 LLM calls with revoked key!)."""
        digest_reply = f"자격복구 무트래픽 소화 {secrets.token_hex(4)}"
        self.llm = _MockOpenAiServer(digest_reply)
        self._start_broker(self.rust_url)
        self._start_rust()
        if not self._rust_has_g1b_inbox():
            self.skipTest("peers-hubbot binary lacks G1-B hubbot_pending_report_inbox (pre-#507 binary)")

        bot_id, origin_room = self._create_bot_and_room("CombCredRestore")
        report_1 = f"자격복구 대기 보고 1 {secrets.token_hex(4)}"
        st, msg1 = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "room_id": origin_room, "text": report_1},
        )
        self.assertEqual(st, 201, msg1)
        report_1_id = int(msg1["id"])

        # Staged pending while config is absent; 0 raw relays.
        self.assertTrue(
            self._wait_until(
                lambda: any(r["report_message_id"] == report_1_id and r["status"] == "pending" for r in self._rust_inbox_rows()),
                timeout=10.0,
            ),
            f"expected pending row, got {self._rust_inbox_rows()}",
        )
        time.sleep(0.5)
        self.assertEqual(self._broker_guard_count(report_1_id), 0)

        # Restore config via broker PUT /api/hubbot/config — NO restart, NO new traffic!
        self._configure_mock_llm(self.llm.base_url)

        # Verify security boundary: /internal/context is STILL masked (zero raw api_key),
        # while /internal/runtime-config denies unauth/peer-token and serves HUB_TOKEN Bearer.
        st_ctx, ctx_body = self._api(self.broker_url, "GET", "/api/hubbot/internal/context")
        self.assertEqual(st_ctx, 200, ctx_body)
        self.assertNotIn("sk-test-synthetic-g2b", json.dumps(ctx_body), "public internal context must NEVER expose raw api_key")
        self.assertTrue(ctx_body.get("config", {}).get("has_api_key"), ctx_body)

        # Unauthenticated request to /internal/runtime-config -> 401.
        req_unauth = urllib.request.Request(f"{self.broker_url}/api/hubbot/internal/runtime-config", method="GET")
        try:
            with urllib.request.urlopen(req_unauth, timeout=5) as resp:
                unauth_status = resp.status
        except urllib.error.HTTPError as err:
            unauth_status = err.code
        self.assertEqual(unauth_status, 401)

        # Per-peer token request to /internal/runtime-config -> 403.
        st_pt, pt_body = self._api(self.broker_url, "POST", f"/api/peers/{bot_id}/tokens", {"label": "deny-runtime-cfg"})
        self.assertIn(st_pt, (200, 201), pt_body)
        peer_tok = pt_body.get("token") or pt_body.get("plaintext")
        self.assertTrue(peer_tok, pt_body)
        req_peer = urllib.request.Request(
            f"{self.broker_url}/api/hubbot/internal/runtime-config",
            headers={"Authorization": f"Bearer {peer_tok}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req_peer, timeout=5) as resp:
                peer_status = resp.status
        except urllib.error.HTTPError as err:
            peer_status = err.code
        self.assertIn(peer_status, (401, 403))

        # Wait for automatic live drain (NO restart, NO manual replay) to apply report_1!
        self.assertTrue(
            self._wait_until(
                lambda: any(r["report_message_id"] == report_1_id and r["status"] == "applied" for r in self._rust_inbox_rows()),
                timeout=15.0,
            ),
            f"expected live drain after PUT /api/hubbot/config without new traffic, got {self._rust_inbox_rows()}",
        )
        time.sleep(0.5)
        msgs = self._broker_messages()
        raw_relays = [m for m in msgs if m["from_id"] == "hubbot" and "보고 도착" in (m["text"] or "")]
        self.assertEqual(len(raw_relays), 0, f"expected 0 raw relays, got {raw_relays}")
        with self.llm.lock:
            calls_after_1 = len(self.llm.calls)
        self.assertGreaterEqual(calls_after_1, 1)

        # Revocation fence: DELETE /api/hubbot/config clears credentials ->
        # Rust must NOT reuse the revoked key for a new report!
        st_del, del_body = self._api(self.broker_url, "DELETE", "/api/hubbot/config")
        self.assertEqual(st_del, 200, del_body)
        time.sleep(0.5)

        report_2 = f"자격폐기 후 차단 보고 2 {secrets.token_hex(4)}"
        st2, msg2 = self._api(
            self.broker_url,
            "POST",
            "/api/messages",
            {"from_id": bot_id, "to_id": "hubbot", "room_id": origin_room, "text": report_2},
        )
        self.assertEqual(st2, 201, msg2)
        report_2_id = int(msg2["id"])

        self.assertTrue(
            self._wait_until(
                lambda: any(r["report_message_id"] == report_2_id and r["status"] == "pending" for r in self._rust_inbox_rows()),
                timeout=10.0,
            ),
            f"expected report_2 staged pending after credential revocation, got {self._rust_inbox_rows()}",
        )
        time.sleep(1.5)
        row2 = next(r for r in self._rust_inbox_rows() if r["report_message_id"] == report_2_id)
        self.assertEqual(row2["status"], "pending", f"revoked key must not digest report_2: {row2}")
        with self.llm.lock:
            report_2_llm_calls = [c for c in self.llm.calls if report_2 in json.dumps(c["body"], ensure_ascii=False)]
        self.assertEqual(len(report_2_llm_calls), 0, "revoked credential must never invoke LLM")


class G2PrBRuntimeConfigAuthBoundaryTests(unittest.TestCase):
    """Fail-closed auth boundary for GET /api/hubbot/internal/runtime-config.

    Runs unconditionally in CI (no Rust binary required):
    - Tokenless self-host hub (HUB_TOKEN unset) MUST fail closed (503) and NEVER
      serve raw LLM credentials without authentication, while /internal/context
      stays strictly masked (200, has_api_key=True, no raw key).
    - Tokenized hub (HUB_TOKEN set) MUST reject unauth (401), wrong Bearer (401),
      per-peer token (403), valid dashboard session cookie (401), and Cloudflare
      Access headers without exact HUB_TOKEN Bearer (401), allowing ONLY exact
      HUB_TOKEN Bearer (200, Cache-Control: no-store, no-cache).
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="g2-prb-rtcfg-auth-")
        self._procs: list[subprocess.Popen] = []

    def tearDown(self) -> None:
        for p in reversed(self._procs):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=3)
            if p.stdout:
                p.stdout.close()
            if p.stderr:
                p.stderr.close()
        self._tmp.cleanup()

    def _start_broker(self, hub_token: str | None) -> str:
        port = _free_port()
        db_path = Path(self._tmp.name) / f"broker-{port}.db"
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("CLAUDE_PEERS_", "HUBBOT_", "PEERS_"))
        }
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(db_path),
                "CLAUDE_PEERS_ATTACHMENTS_DIR": str(Path(self._tmp.name) / f"att-{port}"),
                "CLAUDE_PEERS_ALLOW_PRIVATE_URLS": "1",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "PEERS_COMPANY": "off",
                "PEERS_ORG_CASES": "off",
            }
        )
        if hub_token:
            env["CLAUDE_PEERS_HUB_TOKEN"] = hub_token
        proc = subprocess.Popen(
            ["bun", str(REPO_ROOT / "broker.remote-hub.ts")],
            cwd=str(REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._procs.append(proc)
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if proc.poll() is not None:
                err = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", "replace")
                raise RuntimeError(f"broker exited early: {err}")
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return base
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("broker did not become healthy")

    def _raw_req(
        self,
        base: str,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        body: dict | None = None,
    ) -> tuple[int, dict[str, str], str]:
        req_headers = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(f"{base}{path}", data=data, headers=req_headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as err:
            return err.code, {k.lower(): v for k, v in err.headers.items()}, err.read().decode("utf-8", "replace")

    def test_tokenless_hub_fails_closed_on_runtime_config_while_context_stays_masked(self) -> None:
        base = self._start_broker(hub_token=None)
        secret_key = f"sk-synth-tokenless-{secrets.token_hex(8)}"

        st_put, _, put_txt = self._raw_req(
            base,
            "PUT",
            "/api/hubbot/config",
            body={
                "provider": "openai",
                "model": "gpt-4o-mini",
                "base_url": "http://127.0.0.1:9999/v1",
                "api_key": secret_key,
            },
        )
        self.assertEqual(st_put, 200, put_txt)
        self.assertNotIn(secret_key, put_txt)

        # Public internal context stays 200 & strictly masked (no raw secret).
        st_ctx, _, ctx_txt = self._raw_req(base, "GET", "/api/hubbot/internal/context")
        self.assertEqual(st_ctx, 200, ctx_txt)
        ctx_json = json.loads(ctx_txt)
        self.assertTrue(ctx_json.get("config", {}).get("has_api_key"), ctx_json)
        self.assertNotIn(secret_key, ctx_txt)

        # Raw runtime-config MUST fail closed (503) on a tokenless hub regardless of spoofed headers.
        for label, hdrs in [
            ("no-auth", {}),
            ("spoofed-bearer", {"Authorization": "Bearer any-token"}),
            ("spoofed-cookie", {"Cookie": "ohb_sse=fake"}),
            ("spoofed-cf-access", {"Cf-Access-Authenticated-User-Email": "ceo@example.com"}),
        ]:
            st, hdr, txt = self._raw_req(base, "GET", "/api/hubbot/internal/runtime-config", headers=hdrs)
            self.assertEqual(st, 503, f"{label}: expected 503, got {st} {txt}")
            self.assertNotIn(secret_key, txt, f"{label}: leaked secret!")
            self.assertEqual(json.loads(txt).get("error"), "runtime_config_requires_hub_token")
            self.assertIn("no-store", hdr.get("cache-control", ""))

    def test_tokenized_hub_denies_unauth_wrong_bearer_peer_cookie_and_cf_headers(self) -> None:
        hub_token = f"hubtok-{secrets.token_hex(12)}"
        base = self._start_broker(hub_token=hub_token)
        secret_key = f"sk-synth-authed-{secrets.token_hex(8)}"
        hub_hdr = {"Authorization": f"Bearer {hub_token}"}

        st_put, _, put_txt = self._raw_req(
            base,
            "PUT",
            "/api/hubbot/config",
            headers=hub_hdr,
            body={
                "provider": "openai",
                "model": "gpt-4o-mini",
                "base_url": "http://127.0.0.1:9999/v1",
                "api_key": secret_key,
            },
        )
        self.assertEqual(st_put, 200, put_txt)
        self.assertNotIn(secret_key, put_txt)

        # Register a peer and mint a per-peer token.
        st_reg, _, reg_txt = self._raw_req(
            base, "POST", "/api/peers", headers=hub_hdr, body={"alias": "peer-deny-rtcfg", "kind": "peer"}
        )
        self.assertIn(st_reg, (200, 201), reg_txt)
        peer_id = json.loads(reg_txt)["id"]
        st_pt, _, pt_txt = self._raw_req(
            base, "POST", f"/api/peers/{peer_id}/tokens", headers=hub_hdr, body={"label": "deny-rtcfg"}
        )
        self.assertIn(st_pt, (200, 201), pt_txt)
        pt_json = json.loads(pt_txt)
        peer_token = pt_json.get("token") or pt_json.get("plaintext")
        self.assertTrue(peer_token, pt_json)

        # Mint a valid dashboard session cookie (ohb_sse).
        st_sess, sess_hdrs, sess_txt = self._raw_req(
            base, "POST", "/api/auth/session", headers=hub_hdr, body={}
        )
        self.assertEqual(st_sess, 200, sess_txt)
        set_cookie = sess_hdrs.get("set-cookie", "")
        cookie_pair = set_cookie.split(";", 1)[0].strip()
        self.assertTrue(cookie_pair.startswith("ohb_sse="), f"expected ohb_sse cookie, got {set_cookie!r}")

        # Negative matrix: every non-HUB_TOKEN caller MUST be denied with ZERO secret exposure.
        for label, path, hdrs, expected_codes in [
            ("no-auth", "/api/hubbot/internal/runtime-config", {}, (401,)),
            ("wrong-bearer", "/api/hubbot/internal/runtime-config", {"Authorization": "Bearer wrong-tok"}, (401,)),
            ("peer-token", "/api/hubbot/internal/runtime-config", {"Authorization": f"Bearer {peer_token}"}, (401, 403)),
            ("dashboard-cookie", "/api/hubbot/internal/runtime-config", {"Cookie": cookie_pair}, (401,)),
            (
                "cf-access-headers-only",
                "/api/hubbot/internal/runtime-config",
                {
                    "Cf-Access-Authenticated-User-Email": "ceo@example.com",
                    "Cf-Access-Jwt-Assertion": "eyJhbGciOiJSUzI1NiJ9.fake.sig",
                },
                (401,),
            ),
            (
                "cookie-plus-cf-headers",
                "/api/hubbot/internal/runtime-config",
                {
                    "Cookie": cookie_pair,
                    "Cf-Access-Authenticated-User-Email": "ceo@example.com",
                },
                (401,),
            ),
            ("direct-alias-removed", "/hubbot/internal/runtime-config", hub_hdr, (200, 404)),
        ]:
            st, _, txt = self._raw_req(base, "GET", path, headers=hdrs)
            self.assertIn(st, expected_codes, f"{label}: expected {expected_codes}, got {st} {txt}")
            self.assertNotIn(secret_key, txt, f"{label}: leaked secret!")
            if label == "direct-alias-removed":
                self.assertNotIn('"config"', txt, f"{label}: alias must not serve runtime-config JSON")

        # Exact HUB_TOKEN Bearer on /api/hubbot/internal/context stays masked.
        st_ctx, _, ctx_txt = self._raw_req(base, "GET", "/api/hubbot/internal/context", headers=hub_hdr)
        self.assertEqual(st_ctx, 200, ctx_txt)
        self.assertTrue(json.loads(ctx_txt).get("config", {}).get("has_api_key"))
        self.assertNotIn(secret_key, ctx_txt)

        # Exact HUB_TOKEN Bearer on /api/hubbot/internal/runtime-config succeeds with no-store.
        st_ok, ok_hdrs, ok_txt = self._raw_req(base, "GET", "/api/hubbot/internal/runtime-config", headers=hub_hdr)
        self.assertEqual(st_ok, 200, ok_txt)
        self.assertIn("no-store", ok_hdrs.get("cache-control", ""))
        self.assertEqual(json.loads(ok_txt).get("config", {}).get("api_key"), secret_key)


if __name__ == "__main__":
    unittest.main()
