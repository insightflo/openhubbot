"""Issue #473 Phase 0-B: Hardened HTTPS Pairing & Download-Free Cloud Polling.

Verifies clean-room extensions built directly on OpenHubBot's existing
`broker/peer_tokens.ts` and `createCloudBootstrap` primitives:
1. Preview/crawler-safe `GET` / `HEAD` `/pairing/:code` (0 consumption, 0 token
   mint, `no-store` + `no-referrer` + `noindex`).
2. `POST /api/pairing/claim` with code strictly in JSON body, SHA-256 hashed
   storage in SQLite (`hub_id`-scoped), single-use atomic consumption, and
   scoped `ohb_pt_` peer-token issuance (never `HUB_TOKEN`).
3. Network-drop recovery: mid-flight dropped claim cannot re-read plaintext
   (`410`), safe operator reissue atomically revokes unused (`last_used_at IS
   NULL`) `pairing-bootstrap` tokens, active-peer hijack blocked without
   explicit `reconnect: true`, and revoked tokens return `401` with
   `error="peer_token_revoked"` + `stop_polling=True`.
4. Download-free `POST /api/pairing/poll` quiet-on-empty (`idle=True`,
   peek-first default, zero DB/chat noise) + `POST /api/pairing/respond` with
   exact `room_id` / `reply_to_id` correlation, `idempotency_key` deduplication,
   and strict peer-ownership IDOR protection on `ack_message_ids`.
5. Truthful presence separation (`last_poll_at`, `last_delivery_at`,
   `last_response_at`, `last_verified_at`, `checkin_every_minutes`,
   `expected_reply_latency_sec`).
6. Zero regression on legacy `POST /api/peers/:id/cloud-bootstrap` + `GET /bootstrap/:code`
   and fail-closed operator-only route gates for peer tokens.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class Issue473Phase0BHttpsPairingPollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.tmp.name) / "peers.db"
        cls.port = _free_port()
        cls.hub_token = secrets.token_hex(32)
        env = os.environ.copy()
        env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(cls.port),
            "CLAUDE_PEERS_DB": str(cls.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": cls.hub_token,
        })
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                err = cls.proc.stderr.read() if cls.proc.stderr else ""
                raise RuntimeError(f"broker exited early: {err}")
            try:
                status, _, _ = cls.req("GET", "/health", auth=None)
                if status == 200:
                    break
            except Exception:
                time.sleep(0.05)
        else:
            cls.proc.terminate()
            raise RuntimeError("broker failed to start")

        # Register a synthetic human operator peer once for correlated rooms.
        status, human, _ = cls.req(
            "POST",
            "/api/peers",
            {"alias": "Synthetic-CEO", "role": "human", "kind": "peer"},
        )
        assert status in (200, 201), f"failed to create synthetic human: {status} {human}"
        cls.human_id = human["id"]

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.proc.poll() is None:
            cls.proc.send_signal(signal.SIGTERM)
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
        if cls.proc.stderr:
            cls.proc.stderr.close()
        cls.tmp.cleanup()

    @classmethod
    def req(
        cls,
        method: str,
        path: str,
        body: dict | None = None,
        auth: str | None = "HUB",
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict, dict[str, str]]:
        headers: dict[str, str] = {}
        if auth == "HUB":
            headers["Authorization"] = f"Bearer {cls.hub_token}"
        elif auth:
            headers["Authorization"] = f"Bearer {auth}"
        data: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        request = urllib.request.Request(f"{cls.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=10) as resp:
                raw = resp.read()
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
                return resp.status, parsed, {k.lower(): v for k, v in resp.headers.items()}
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
            return exc.code, parsed, {k.lower(): v for k, v in exc.headers.items()}

    def _create_bot(self, alias: str) -> str:
        status, body, _ = self.req(
            "POST",
            "/api/peers",
            {"alias": alias, "role": "bot", "kind": "service", "service_config": {"adapter": "web", "endpoint": "https://synthetic-dot.example.invalid"}},
        )
        self.assertIn(status, (200, 201), body)
        return body["id"]

    def _db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def test_preview_get_and_head_never_consume_code_or_mint_token(self) -> None:
        bot_id = self._create_bot("Dot-Preview-Test")
        status, created, hdrs = self.req(
            "POST",
            f"/api/peers/{bot_id}/pairing",
            {"adapter_kind": "http_poll", "ttl_sec": 300},
        )
        self.assertEqual(status, 201, created)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        code = created["code"]
        self.assertTrue(code.startswith("ohb_pair_"))
        self.assertFalse(created["get_consumes_code"])

        # Verify raw pairing code is NEVER persisted in SQLite (SHA-256 hash only).
        with self._db() as conn:
            row = conn.execute(
                "SELECT code_prefix, code_hash, claimed_at, issued_token_id FROM pairing_bootstrap_codes WHERE peer_id = ?",
                (bot_id,),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["code_hash"], hashlib.sha256(code.encode("utf-8")).hexdigest())
            self.assertNotIn(code, row["code_prefix"])
            self.assertIsNone(row["claimed_at"])
            self.assertIsNone(row["issued_token_id"])

        # Simulate link previewers / crawlers hitting GET & HEAD repeatedly.
        for _ in range(3):
            st_get, body_get, h_get = self.req("GET", f"/pairing/{code}", auth=None)
            self.assertEqual(st_get, 200, body_get)
            self.assertEqual(body_get.get("status"), "ready")
            self.assertFalse(body_get.get("get_consumes_code"))
            self.assertEqual(body_get.get("claim_method"), "POST")
            self.assertNotIn("broker_auth", body_get)
            self.assertNotIn("token", body_get)
            self.assertEqual(h_get.get("cache-control"), "no-store")
            self.assertIn("noindex", h_get.get("x-robots-tag", ""))

            st_head, _, h_head = self.req("HEAD", f"/pairing/{code}", auth=None)
            self.assertEqual(st_head, 200)
            self.assertEqual(h_head.get("cache-control"), "no-store")

        # Zero tokens minted by preview hits.
        st_tok, tok_list, _ = self.req("GET", f"/api/peers/{bot_id}/tokens")
        self.assertEqual(st_tok, 200)
        self.assertEqual(tok_list["tokens"], [])

        # Real bot claims via POST with code in JSON body.
        st_claim, claimed, h_claim = self.req(
            "POST",
            "/api/pairing/claim",
            {"code": code, "claim_nonce": "nonce-1", "checkin_every_minutes": 5},
            auth=None,
        )
        self.assertEqual(st_claim, 200, claimed)
        self.assertEqual(h_claim.get("cache-control"), "no-store")
        self.assertTrue(claimed["broker_auth"].startswith("ohb_pt_"))
        self.assertNotEqual(claimed["broker_auth"], self.hub_token)
        self.assertTrue(claimed["stop_on_401"])
        self.assertEqual(claimed["checkin_every_minutes"], 5)
        self.assertEqual(claimed["expected_reply_latency_sec"], {"avg_sec": 150, "max_sec": 300})

        # Second claim and subsequent preview return 410 (strictly single-use).
        st_dup, dup_body, _ = self.req("POST", "/api/pairing/claim", {"code": code}, auth=None)
        self.assertEqual(st_dup, 410, dup_body)
        self.assertEqual(dup_body.get("error"), "pairing_expired_or_used")
        st_after, _, _ = self.req("GET", f"/pairing/{code}", auth=None)
        self.assertEqual(st_after, 410)

    def test_network_drop_recovery_safe_reissue_reconnect_guard_and_401_stop(self) -> None:
        bot_id = self._create_bot("Dot-Recovery-Test")
        # 1) Mint code #1, claim it, simulate mid-flight drop (token never used).
        st1, p1, _ = self.req("POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"})
        self.assertEqual(st1, 201)
        st_c1, c1, _ = self.req("POST", "/api/pairing/claim", {"code": p1["code"]}, auth=None)
        self.assertEqual(st_c1, 200)
        dropped_token = c1["broker_auth"]

        # Retrying same code fails closed (plaintext is never returned twice).
        st_retry, _, _ = self.req("POST", "/api/pairing/claim", {"code": p1["code"]}, auth=None)
        self.assertEqual(st_retry, 410)

        # 2) Operator safe reissue: peer has NOT used dropped_token (last_used_at IS NULL),
        #    so reissue succeeds without reconnect=true AND atomically revokes dropped_token.
        st2, p2, _ = self.req("POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"})
        self.assertEqual(st2, 201, p2)
        self.assertEqual(p2["revoked_unused_tokens"], 1)

        # Dropped token immediately gets 401 peer_token_revoked + stop_polling=True.
        st_dead, dead_body, _ = self.req("POST", "/api/pairing/poll", {}, auth=dropped_token)
        self.assertEqual(st_dead, 401, dead_body)
        self.assertEqual(dead_body.get("error"), "peer_token_revoked")
        self.assertTrue(dead_body.get("stop_polling"))

        # 3) Claim code #2 and actively use the token.
        st_c2, c2, _ = self.req("POST", "/api/pairing/claim", {"code": p2["code"], "checkin_every_minutes": 15}, auth=None)
        self.assertEqual(st_c2, 200)
        live_token = c2["broker_auth"]
        st_poll, poll_body, _ = self.req("POST", "/api/pairing/poll", {"checkin_every_minutes": 15}, auth=live_token)
        self.assertEqual(st_poll, 200, poll_body)
        self.assertTrue(poll_body["idle"])

        # 4) Active-peer hijack guard: minting a new pairing without reconnect=true is rejected (409).
        st_block, block_body, _ = self.req("POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"})
        self.assertEqual(st_block, 409, block_body)
        self.assertEqual(block_body.get("error"), "peer_active_reconnect_required")

        # 5) Explicit reconnect=true succeeds and revokes the old live token upon claim.
        st3, p3, _ = self.req(
            "POST",
            f"/api/peers/{bot_id}/pairing",
            {"adapter_kind": "http_poll", "reconnect": True},
        )
        self.assertEqual(st3, 201, p3)
        st_c3, c3, _ = self.req("POST", "/api/pairing/claim", {"code": p3["code"]}, auth=None)
        self.assertEqual(st_c3, 200, c3)
        replacement_token = c3["broker_auth"]

        # Old live token now returns 401 stop_polling=True; replacement works.
        st_old, old_body, _ = self.req("POST", "/api/pairing/poll", {}, auth=live_token)
        self.assertEqual(st_old, 401, old_body)
        self.assertEqual(old_body.get("error"), "peer_token_revoked")
        self.assertTrue(old_body.get("stop_polling"))

        st_new, new_body, _ = self.req("POST", "/api/pairing/poll", {}, auth=replacement_token)
        self.assertEqual(st_new, 200, new_body)
        self.assertTrue(new_body["idle"])

    def test_cloud_poll_quiet_on_empty_correlation_dedup_and_truthful_presence(self) -> None:
        bot_id = self._create_bot("Dot-Poll-E2E")
        other_bot_id = self._create_bot("Dot-Other-Peer")
        _, p, _ = self.req("POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"})
        _, c, _ = self.req("POST", "/api/pairing/claim", {"code": p["code"], "checkin_every_minutes": 10}, auth=None)
        bot_token = c["broker_auth"]

        # Quiet-on-empty: zero messages, idle=True, zero DB message noise, last_delivery_at stays null.
        with self._db() as conn:
            msg_count_before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        st_idle, idle_body, _ = self.req("POST", "/api/pairing/poll", {"checkin_every_minutes": 10}, auth=bot_token)
        self.assertEqual(st_idle, 200, idle_body)
        self.assertTrue(idle_body["idle"])
        self.assertEqual(idle_body["messages"], [])
        with self._db() as conn:
            msg_count_after = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        self.assertEqual(msg_count_before, msg_count_after)

        st_meta1, meta1, _ = self.req("GET", f"/api/peers/{bot_id}/pairing")
        self.assertEqual(st_meta1, 200)
        self.assertIsNotNone(meta1["adapter_state"]["last_poll_at"])
        self.assertIsNone(meta1["adapter_state"]["last_delivery_at"])
        self.assertIsNone(meta1["adapter_state"]["last_response_at"])
        self.assertIsNone(meta1["adapter_state"]["last_verified_at"])

        # Issue an operator verification challenge to bot_id and a separate message to other_bot_id (for IDOR check).
        room_id = f"direct:{bot_id}"
        st_ch, ch_body, _ = self.req(
            "POST",
            "/api/pairing/challenge",
            {"peer_id": bot_id, "from_id": self.human_id, "ttl_sec": 300},
        )
        self.assertEqual(st_ch, 201, ch_body)
        ping_id = ch_body["message_id"]
        challenge_id = ch_body["challenge_id"]
        challenge_nonce = ch_body["nonce"]
        self.assertEqual(ch_body["room_id"], room_id)

        st_other, other_msg, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": other_bot_id, "room_id": f"direct:{other_bot_id}", "text": "private other msg", "auto_task": False},
        )
        self.assertEqual(st_other, 201, other_msg)
        other_msg_id = other_msg["id"]

        # Poll returns ping (peek-first default: still undelivered if bot crashes before reply)
        # and marks pairing_verification_challenges.polled_at.
        st_p1, p1_body, _ = self.req("POST", "/api/pairing/poll", {"checkin_every_minutes": 10}, auth=bot_token)
        self.assertEqual(st_p1, 200, p1_body)
        self.assertFalse(p1_body["idle"])
        self.assertEqual([m["id"] for m in p1_body["messages"]], [ping_id])
        self.assertEqual(p1_body["messages"][0]["room_id"], room_id)

        # Delivery != response proof: last_delivery_at set, last_response_at still null.
        _, meta2, _ = self.req("GET", f"/api/peers/{bot_id}/pairing")
        self.assertIsNotNone(meta2["adapter_state"]["last_delivery_at"])
        self.assertIsNone(meta2["adapter_state"]["last_response_at"])

        # Respond with exact room_id + reply_to_id + challenge_id + nonce + idempotency_key + attempted IDOR ack.
        idem_key = f"reply-{ping_id}-attempt"
        st_r1, r1_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_id,
                "reply_to_id": ping_id,
                "challenge_id": challenge_id,
                "nonce": challenge_nonce,
                "text": "synthetic pong #473",
                "idempotency_key": idem_key,
                "ack_message_ids": [ping_id, other_msg_id],
            },
            auth=bot_token,
        )
        self.assertEqual(st_r1, 201, r1_body)
        self.assertFalse(r1_body["duplicate"])
        self.assertEqual(r1_body["room_id"], room_id)
        self.assertEqual(r1_body["reply_to_id"], ping_id)
        self.assertEqual(r1_body["acked_ids"], [ping_id])  # other_msg_id MUST NOT be acked!
        self.assertTrue(r1_body["verified_correlation"])

        # Confirm IDOR defense: other_bot_id's message is still delivered=0 in DB.
        with self._db() as conn:
            other_deliv = conn.execute("SELECT delivered FROM messages WHERE id = ?", (other_msg_id,)).fetchone()[0]
            ping_deliv = conn.execute("SELECT delivered FROM messages WHERE id = ?", (ping_id,)).fetchone()[0]
        self.assertEqual(other_deliv, 0)
        self.assertEqual(ping_deliv, 1)

        # Duplicate network retry with same idempotency_key returns existing message_id with 0 new rows.
        st_r2, r2_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_id,
                "reply_to_id": ping_id,
                "text": "synthetic pong #473",
                "idempotency_key": idem_key,
            },
            auth=bot_token,
        )
        self.assertEqual(st_r2, 200, r2_body)
        self.assertTrue(r2_body["duplicate"])
        self.assertEqual(r2_body["message_id"], r1_body["message_id"])

        # Next poll is quiet-on-empty again.
        st_p2, p2_body, _ = self.req("POST", "/api/pairing/poll", {}, auth=bot_token)
        self.assertEqual(st_p2, 200)
        self.assertTrue(p2_body["idle"])

        # Truthful presence now shows last_response_at and last_verified_at.
        _, meta3, _ = self.req("GET", f"/api/peers/{bot_id}/pairing")
        self.assertIsNotNone(meta3["adapter_state"]["last_response_at"])
        self.assertIsNotNone(meta3["adapter_state"]["last_verified_at"])

    def test_security_boundaries_and_legacy_bootstrap_compatibility(self) -> None:
        bot_a = self._create_bot("Dot-Sec-A")
        bot_b = self._create_bot("Dot-Sec-B")
        _, p_a, _ = self.req("POST", f"/api/peers/{bot_a}/pairing", {"adapter_kind": "http_poll"})
        _, c_a, _ = self.req("POST", "/api/pairing/claim", {"code": p_a["code"]}, auth=None)
        token_a = c_a["broker_auth"]

        # Peer token CANNOT mint/list/revoke pairings or issue verification challenges (403).
        for method, path, payload in [
            ("POST", f"/api/peers/{bot_b}/pairing", {"adapter_kind": "http_poll"}),
            ("GET", f"/api/peers/{bot_a}/pairing", None),
            ("DELETE", f"/api/peers/{bot_a}/pairing/{p_a['record']['id']}", None),
            ("POST", "/api/pairing/challenge", {"peer_id": bot_a}),
        ]:
            st, _, _ = self.req(method, path, payload, auth=token_a)
            self.assertEqual(st, 403, f"{method} {path} should be 403 for peer token")

        # Peer token CANNOT spoof another peer on poll or respond.
        st_sp1, _, _ = self.req("POST", "/api/pairing/poll", {"peer_id": bot_b}, auth=token_a)
        self.assertEqual(st_sp1, 403)
        st_sp2, _, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"from_id": bot_b, "to_id": self.human_id, "text": "spoof"},
            auth=token_a,
        )
        self.assertEqual(st_sp2, 403)

        # Operator explicit revoke stops unclaimed code before claim.
        _, p_rev, _ = self.req("POST", f"/api/peers/{bot_b}/pairing", {"adapter_kind": "http_poll"})
        st_del, _, _ = self.req("DELETE", f"/api/peers/{bot_b}/pairing/{p_rev['record']['id']}")
        self.assertEqual(st_del, 200)
        st_rev_claim, _, _ = self.req("POST", "/api/pairing/claim", {"code": p_rev["code"]}, auth=None)
        self.assertEqual(st_rev_claim, 410)

        # Existing legacy cloud-bootstrap path remains 100% intact for backward compatibility.
        st_leg, leg, _ = self.req("POST", f"/api/peers/{bot_b}/cloud-bootstrap", {"send": False})
        self.assertEqual(st_leg, 201, leg)
        leg_path = leg["install_url"].split(self.base, 1)[1]
        st_leg_get, leg_payload, _ = self.req("GET", leg_path, auth=None)
        self.assertEqual(st_leg_get, 200, leg_payload)
        self.assertTrue(leg_payload["broker_auth"].startswith("ohb_pt_"))

    def test_counterexample_foreign_room_and_message_rejected_403(self) -> None:
        bot_a = self._create_bot("Dot-Counter-A")
        bot_b = self._create_bot("Dot-Counter-B")
        _, p_a, _ = self.req("POST", f"/api/peers/{bot_a}/pairing", {"adapter_kind": "http_poll"})
        _, c_a, _ = self.req("POST", "/api/pairing/claim", {"code": p_a["code"]}, auth=None)
        token_a = c_a["broker_auth"]

        # Send a private message to B in direct:B.
        st_b, msg_b, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": bot_b, "room_id": f"direct:{bot_b}", "text": "secret msg for B", "auto_task": False},
        )
        self.assertEqual(st_b, 201, msg_b)
        msg_b_id = msg_b["id"]

        with self._db() as conn:
            msg_count_before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

        # Maradot's exact counterexample: paired peer A (never polled once!) posts to direct:B with B's reply_to_id.
        st_cx, cx_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"room_id": f"direct:{bot_b}", "reply_to_id": msg_b_id, "text": "synthetic foreign response"},
            auth=token_a,
        )
        self.assertEqual(st_cx, 403, cx_body)
        self.assertEqual(cx_body.get("error"), "foreign_room_or_message_forbidden")

        # Cross-room mismatch: A's own room_id with B's message reply_to_id -> 403.
        st_cross, cross_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"room_id": f"direct:{bot_a}", "reply_to_id": msg_b_id, "text": "cross room spoof"},
            auth=token_a,
        )
        self.assertEqual(st_cross, 403, cross_body)
        self.assertEqual(cross_body.get("error"), "foreign_room_or_message_forbidden")

        # Foreign direct:B room even without reply_to_id -> 403.
        st_fdir, fdir_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"room_id": f"direct:{bot_b}", "to_id": self.human_id, "text": "foreign direct room send"},
            auth=token_a,
        )
        self.assertEqual(st_fdir, 403, fdir_body)
        self.assertEqual(fdir_body.get("error"), "foreign_room_or_message_forbidden")

        # NULL room_id parent message must NEVER pass via room_id IS NULL fallback -> 403.
        with self._db() as conn:
            cur = conn.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, room_id) VALUES (?, ?, ?, ?, 0, NULL)",
                (self.human_id, bot_a, "legacy null room msg", "2026-12-31T00:00:00.000Z"),
            )
            null_room_msg_id = int(cur.lastrowid)
            conn.commit()
        st_null, null_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"room_id": f"direct:{bot_a}", "reply_to_id": null_room_msg_id, "text": "null room fallback"},
            auth=token_a,
        )
        self.assertEqual(st_null, 403, null_body)
        self.assertEqual(null_body.get("error"), "foreign_room_or_message_forbidden")

        # Confirm ZERO messages were sent by A and ALL verification/poll/delivery timestamps stay null.
        with self._db() as conn:
            msg_count_after = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        self.assertEqual(msg_count_after, msg_count_before + 1)  # only the manually inserted null_room_msg_id
        _, meta_a, _ = self.req("GET", f"/api/peers/{bot_a}/pairing")
        st_a = meta_a["adapter_state"]
        self.assertIsNone(st_a["last_poll_at"])
        self.assertIsNone(st_a["last_delivery_at"])
        self.assertIsNone(st_a["last_response_at"])
        self.assertIsNone(st_a["last_verified_at"])

        # Legitimate peer-to-peer send to B (no foreign direct:B room) still returns 201, verified_correlation=False.
        st_p2p, p2p_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"to_id": bot_b, "text": "legitimate peer-to-peer hello"},
            auth=token_a,
        )
        self.assertEqual(st_p2p, 201, p2p_body)
        self.assertFalse(p2p_body["verified_correlation"])
        self.assertIsNone(p2p_body["last_verified_at"])

    def test_unpolled_own_message_and_invalid_challenges_never_verify(self) -> None:
        bot_a = self._create_bot("Dot-NoPoll-A")
        _, p_a, _ = self.req("POST", f"/api/peers/{bot_a}/pairing", {"adapter_kind": "http_poll"})
        _, c_a, _ = self.req("POST", "/api/pairing/claim", {"code": p_a["code"]}, auth=None)
        token_a = c_a["broker_auth"]
        room_a = f"direct:{bot_a}"

        # 1) Own non-challenge message addressed to A, never polled -> 201 allowed, verified_correlation=False, last_verified_at=None.
        st_m, msg_a, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": bot_a, "room_id": room_a, "text": "plain msg to A", "auto_task": False},
        )
        self.assertEqual(st_m, 201)
        st_r_plain, r_plain, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {"room_id": room_a, "reply_to_id": msg_a["id"], "text": "reply without polling"},
            auth=token_a,
        )
        self.assertEqual(st_r_plain, 201, r_plain)
        self.assertFalse(r_plain["verified_correlation"])
        self.assertIsNone(r_plain["last_verified_at"])

        # 2) Real challenge issued, but A NEVER polled it -> even with right challenge_id+nonce, verified_correlation=False.
        st_ch0, ch0, _ = self.req(
            "POST",
            "/api/pairing/challenge",
            {"peer_id": bot_a, "from_id": self.human_id, "ttl_sec": 300},
        )
        self.assertEqual(st_ch0, 201, ch0)
        st_unpolled, r_unpolled, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch0["message_id"],
                "challenge_id": ch0["challenge_id"],
                "nonce": ch0["nonce"],
                "text": "guessing before poll",
            },
            auth=token_a,
        )
        self.assertEqual(st_unpolled, 201, r_unpolled)
        self.assertFalse(r_unpolled["verified_correlation"])
        self.assertIsNone(r_unpolled["last_verified_at"])

        # 3) Issue fresh challenge, poll it first, then test wrong nonce and wrong challenge_id -> verified_correlation=False.
        st_ch, ch, _ = self.req(
            "POST",
            "/api/pairing/challenge",
            {"peer_id": bot_a, "from_id": self.human_id, "ttl_sec": 300},
        )
        self.assertEqual(st_ch, 201, ch)
        st_poll, poll_b, _ = self.req("POST", "/api/pairing/poll", {}, auth=token_a)
        self.assertEqual(st_poll, 200)
        self.assertIn(ch["message_id"], [m["id"] for m in poll_b["messages"]])

        st_wn, r_wn, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch["message_id"],
                "challenge_id": ch["challenge_id"],
                "nonce": "00000000000000000000000000000000",
                "text": f"wrong nonce body even if text has {ch['nonce']}",
                "ack_reply_target": False,
            },
            auth=token_a,
        )
        self.assertEqual(st_wn, 201, r_wn)
        self.assertFalse(r_wn["verified_correlation"])
        self.assertIsNone(r_wn["last_verified_at"])

        st_wc, r_wc, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch["message_id"],
                "challenge_id": "chg_wrong_id",
                "nonce": ch["nonce"],
                "text": "wrong challenge id",
                "ack_reply_target": False,
            },
            auth=token_a,
        )
        self.assertEqual(st_wc, 201, r_wc)
        self.assertFalse(r_wc["verified_correlation"])
        self.assertIsNone(r_wc["last_verified_at"])

        # 4) Expire the challenge in SQLite -> valid challenge_id + nonce MUST fail verification.
        with self._db() as conn:
            conn.execute(
                "UPDATE pairing_verification_challenges SET expires_at = ? WHERE challenge_id = ?",
                ("2000-01-01T00:00:00.000Z", ch["challenge_id"]),
            )
            conn.commit()
        st_exp, r_exp, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch["message_id"],
                "challenge_id": ch["challenge_id"],
                "nonce": ch["nonce"],
                "text": "expired challenge pong",
            },
            auth=token_a,
        )
        self.assertEqual(st_exp, 201, r_exp)
        self.assertFalse(r_exp["verified_correlation"])
        self.assertIsNone(r_exp["last_verified_at"])

    def test_challenge_poll_respond_single_use_and_text_nonce_echo(self) -> None:
        bot_a = self._create_bot("Dot-Challenge-Verify")
        _, p_a, _ = self.req("POST", f"/api/peers/{bot_a}/pairing", {"adapter_kind": "http_poll"})
        _, c_a, _ = self.req("POST", "/api/pairing/claim", {"code": p_a["code"]}, auth=None)
        token_a = c_a["broker_auth"]
        room_a = f"direct:{bot_a}"

        # Challenge #1: explicit challenge_id + nonce -> verified_correlation=True, single-use.
        st_ch1, ch1, _ = self.req("POST", "/api/pairing/challenge", {"peer_id": bot_a, "from_id": self.human_id})
        self.assertEqual(st_ch1, 201, ch1)
        st_p1, p1_b, _ = self.req("POST", "/api/pairing/poll", {}, auth=token_a)
        self.assertEqual(st_p1, 200)
        self.assertIn(ch1["message_id"], [m["id"] for m in p1_b["messages"]])

        st_ok1, ok1, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch1["message_id"],
                "challenge_id": ch1["challenge_id"],
                "nonce": ch1["nonce"],
                "text": "verified pong 1",
            },
            auth=token_a,
        )
        self.assertEqual(st_ok1, 201, ok1)
        self.assertTrue(ok1["verified_correlation"])
        first_verified_at = ok1["last_verified_at"]
        self.assertIsNotNone(first_verified_at)

        with self._db() as conn:
            ch_row = conn.execute(
                "SELECT polled_at, verified_at FROM pairing_verification_challenges WHERE challenge_id = ?",
                (ch1["challenge_id"],),
            ).fetchone()
            self.assertIsNotNone(ch_row["polled_at"])
            self.assertIsNotNone(ch_row["verified_at"])

        # Replaying same challenge with a new respond does NOT re-verify or advance last_verified_at.
        st_rep, rep, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch1["message_id"],
                "challenge_id": ch1["challenge_id"],
                "nonce": ch1["nonce"],
                "text": "replayed pong 1",
            },
            auth=token_a,
        )
        self.assertEqual(st_rep, 201, rep)
        self.assertFalse(rep["verified_correlation"])
        self.assertEqual(rep["last_verified_at"], first_verified_at)

        # Challenge #2: challenge_id & nonce omitted from body, exact nonce echoed in text -> verified_correlation=True.
        st_ch2, ch2, _ = self.req("POST", "/api/pairing/challenge", {"peer_id": bot_a, "from_id": self.human_id})
        self.assertEqual(st_ch2, 201, ch2)
        st_p2, _, _ = self.req("POST", "/api/pairing/poll", {}, auth=token_a)
        self.assertEqual(st_p2, 200)
        st_ok2, ok2, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_a,
                "reply_to_id": ch2["message_id"],
                "text": f"Echoing nonce {ch2['nonce']} back to hub",
            },
            auth=token_a,
        )
        self.assertEqual(st_ok2, 201, ok2)
        self.assertTrue(ok2["verified_correlation"])

    def test_claim_rejects_query_string_code_400(self) -> None:
        bot_id = self._create_bot("Dot-QueryCode-Guard")
        st_p, p, _ = self.req("POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"})
        self.assertEqual(st_p, 201)
        code = p["code"]

        st_qs1, qs1, h_qs1 = self.req("POST", f"/api/pairing/claim?code={code}", {}, auth=None)
        self.assertEqual(st_qs1, 400, qs1)
        self.assertEqual(qs1.get("error"), "code_must_be_in_body")
        self.assertEqual(h_qs1.get("cache-control"), "no-store")

        st_qs2, qs2, _ = self.req("POST", f"/api/pairing/claim?code={code}", {"code": code}, auth=None)
        self.assertEqual(st_qs2, 400, qs2)
        self.assertEqual(qs2.get("error"), "code_must_be_in_body")

        # Code was NOT burned by the rejected query-string requests; body-only claim still works.
        st_ok, ok_body, _ = self.req("POST", "/api/pairing/claim", {"code": code}, auth=None)
        self.assertEqual(st_ok, 200, ok_body)
        self.assertTrue(ok_body["broker_auth"].startswith("ohb_pt_"))

    def test_broker_restart_idempotency_persistence(self) -> None:
        def _http_call(base: str, method: str, path: str, body: dict | None, token: str | None) -> tuple[int, dict]:
            headers: dict[str, str] = {}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            data = None
            if body is not None:
                headers["Content-Type"] = "application/json"
                data = json.dumps(body).encode("utf-8")
            req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    raw = resp.read()
                    return resp.status, json.loads(raw.decode("utf-8")) if raw else {}
            except urllib.error.HTTPError as exc:
                raw = exc.read()
                return exc.code, json.loads(raw.decode("utf-8")) if raw else {}

        def _start_broker(db_path: Path, port: int, hub_tok: str) -> subprocess.Popen:
            env = os.environ.copy()
            env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
            env.update({
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_PORT": str(port),
                "CLAUDE_PEERS_DB": str(db_path),
                "CLAUDE_PEERS_HUB_TOKEN": hub_tok,
            })
            proc = subprocess.Popen(
                ["bun", str(BROKER_PATH)],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
            )
            base = f"http://127.0.0.1:{port}"
            deadline = time.time() + 15.0
            while time.time() < deadline:
                if proc.poll() is not None:
                    err = proc.stderr.read() if proc.stderr else ""
                    raise RuntimeError(f"restart test broker exited early: {err}")
                try:
                    st, _ = _http_call(base, "GET", "/health", None, None)
                    if st == 200:
                        return proc
                except Exception:
                    time.sleep(0.05)
            proc.terminate()
            raise RuntimeError("restart test broker startup timeout")

        def _stop_broker(proc: subprocess.Popen) -> None:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if proc.stderr:
                proc.stderr.close()

        with tempfile.TemporaryDirectory(prefix="ohb-restart-") as tmp_dir:
            db_path = Path(tmp_dir) / "peers.db"
            hub_tok = secrets.token_hex(32)
            port1 = _free_port()
            base1 = f"http://127.0.0.1:{port1}"
            proc1 = _start_broker(db_path, port1, hub_tok)
            try:
                st_h, human = _http_call(base1, "POST", "/api/peers", {"alias": "Restart-Human", "role": "human", "kind": "peer"}, hub_tok)
                self.assertIn(st_h, (200, 201), human)
                st_b, bot = _http_call(base1, "POST", "/api/peers", {"alias": "Restart-Bot", "role": "bot", "kind": "service", "service_config": {"adapter": "web", "endpoint": "https://restart-bot.example.invalid"}}, hub_tok)
                self.assertIn(st_b, (200, 201), bot)
                bot_id = bot["id"]
                _, p = _http_call(base1, "POST", f"/api/peers/{bot_id}/pairing", {"adapter_kind": "http_poll"}, hub_tok)
                _, c = _http_call(base1, "POST", "/api/pairing/claim", {"code": p["code"]}, None)
                bot_tok = c["broker_auth"]

                idem_key = "restart-persisted-key-1"
                st_r1, r1 = _http_call(
                    base1,
                    "POST",
                    "/api/pairing/respond",
                    {"to_id": human["id"], "room_id": f"direct:{bot_id}", "text": "atomic before restart", "idempotency_key": idem_key},
                    bot_tok,
                )
                self.assertEqual(st_r1, 201, r1)
                first_msg_id = r1["message_id"]
            finally:
                _stop_broker(proc1)

            # Restart a brand-new broker process on the EXACT SAME SQLite DB.
            port2 = _free_port()
            base2 = f"http://127.0.0.1:{port2}"
            proc2 = _start_broker(db_path, port2, hub_tok)
            try:
                with sqlite3.connect(db_path) as conn:
                    count_before = conn.execute("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,)).fetchone()[0]
                    idem_rows = conn.execute(
                        "SELECT message_id FROM pairing_respond_idempotency WHERE peer_id = ? AND idempotency_key = ?",
                        (bot_id, idem_key),
                    ).fetchall()
                self.assertEqual(count_before, 1)
                self.assertEqual([r[0] for r in idem_rows], [first_msg_id])

                st_r2, r2 = _http_call(
                    base2,
                    "POST",
                    "/api/pairing/respond",
                    {"to_id": human["id"], "room_id": f"direct:{bot_id}", "text": "atomic before restart", "idempotency_key": idem_key},
                    bot_tok,
                )
                self.assertEqual(st_r2, 200, r2)
                self.assertTrue(r2["duplicate"])
                self.assertEqual(r2["message_id"], first_msg_id)

                with sqlite3.connect(db_path) as conn:
                    count_after = conn.execute("SELECT COUNT(*) FROM messages WHERE from_id = ?", (bot_id,)).fetchone()[0]
                self.assertEqual(count_after, 1)
            finally:
                _stop_broker(proc2)


if __name__ == "__main__":
    unittest.main()
