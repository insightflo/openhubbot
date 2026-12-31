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

        # Send a synthetic ping to bot_id and a separate message to other_bot_id (for IDOR check).
        room_id = f"direct:{bot_id}"
        st_ping, ping_body, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": bot_id, "room_id": room_id, "text": "synthetic ping #473", "auto_task": False},
        )
        self.assertEqual(st_ping, 201, ping_body)
        ping_id = ping_body["id"]

        st_other, other_msg, _ = self.req(
            "POST",
            "/api/messages",
            {"from_id": self.human_id, "to_id": other_bot_id, "room_id": f"direct:{other_bot_id}", "text": "private other msg", "auto_task": False},
        )
        self.assertEqual(st_other, 201, other_msg)
        other_msg_id = other_msg["id"]

        # Poll returns ping (peek-first default: still undelivered if bot crashes before reply).
        st_p1, p1_body, _ = self.req("POST", "/api/pairing/poll", {"checkin_every_minutes": 10}, auth=bot_token)
        self.assertEqual(st_p1, 200, p1_body)
        self.assertFalse(p1_body["idle"])
        self.assertEqual([m["id"] for m in p1_body["messages"]], [ping_id])
        self.assertEqual(p1_body["messages"][0]["room_id"], room_id)

        # Delivery != response proof: last_delivery_at set, last_response_at still null.
        _, meta2, _ = self.req("GET", f"/api/peers/{bot_id}/pairing")
        self.assertIsNotNone(meta2["adapter_state"]["last_delivery_at"])
        self.assertIsNone(meta2["adapter_state"]["last_response_at"])

        # Respond with exact room_id + reply_to_id + idempotency_key + attempted IDOR ack of other_msg_id.
        idem_key = f"reply-{ping_id}-attempt"
        st_r1, r1_body, _ = self.req(
            "POST",
            "/api/pairing/respond",
            {
                "room_id": room_id,
                "reply_to_id": ping_id,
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

        # Peer token CANNOT mint/list/revoke pairings (fail-closed operator gate -> 403).
        for method, path, payload in [
            ("POST", f"/api/peers/{bot_b}/pairing", {"adapter_kind": "http_poll"}),
            ("GET", f"/api/peers/{bot_a}/pairing", None),
            ("DELETE", f"/api/peers/{bot_a}/pairing/{p_a['record']['id']}", None),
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


if __name__ == "__main__":
    unittest.main()
