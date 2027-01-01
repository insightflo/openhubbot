"""G2 PR-A regression tests: MCP OAuth 2.1 security & lifecycle hardening (#473).

Covers the five hardening items on broker/mcp_oauth.ts + broker.remote-hub.ts:
 1. `offline_access` discovery advertisement and scope normalization/preservation.
 2. Immutable `peer_id` binding: bound once at approval, rename keeps the id,
    deleted peers never resurrect (401 invalid_token), and `deletePeerCascade`
    revokes tokens + unused codes immediately.
 3. Absolute `family_expires_at` ceiling: refresh rotation preserves and clamps
    to it, and past it the whole family is rejected with invalid_grant.
 4. Operator-only `GET /api/mcp/oauth/sessions` + family/peer revoke routes,
    with 403 for bot and human peer tokens and no raw-token leakage.
 5. Authenticated operator (dashboard cookie) 1-click `/oauth/authorize`
    without the raw hub token, preserving the self-hosted hub-token form.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
TOKEN = "g2-pra-oauth-hub-token"
REDIRECT_URI = "http://127.0.0.1:9999/callback"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _pkce(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _mcp_initialize_body() -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "g2-oauth-test", "version": "1.0"},
        },
    }


class McpOAuthG2HardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "peers.db"
        self.process: subprocess.Popen[str] | None = None
        self.broker_output = ""
        self._start_broker()

    def tearDown(self) -> None:
        self._stop_broker()
        self.tempdir.cleanup()

    # --- broker helpers -----------------------------------------------------
    def _start_broker(self, env_extra: dict[str, str] | None = None, token: str = TOKEN, port: int | None = None) -> None:
        self.token = token
        self.port = port if port is not None else _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        env = os.environ.copy()
        for key in (
            "CLAUDE_PEERS_PUBLIC_URL",
            "PEERS_PUBLIC_URL",
            "CLAUDE_PEERS_MCP_OAUTH",
            "CLAUDE_PEERS_STALE_TIMEOUT_MS",
        ):
            env.pop(key, None)
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(self.port),
                "CLAUDE_PEERS_DB": str(self.db_path),
                "CLAUDE_PEERS_HUB_TOKEN": token,
                "CLAUDE_PEERS_STALE_TIMEOUT_MS": "60000",
            }
        )
        if env_extra:
            env.update(env_extra)
        self.process = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.process.poll() is not None:
                stdout, stderr = self.process.communicate()
                self.fail(f"broker exited early ({self.process.returncode}): {stdout}\n{stderr}")
            try:
                urllib.request.urlopen(f"{self.base_url}/health", timeout=0.2).read()
                return
            except Exception:
                time.sleep(0.05)
        self.fail("broker did not become healthy")

    def _stop_broker(self) -> None:
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
        try:
            stdout, stderr = self.process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            stdout, stderr = self.process.communicate()
        self.broker_output += (stdout or "") + (stderr or "")
        self.process = None

    def _req(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        form: dict[str, str] | None = None,
        token: str | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        hdrs = dict(headers or {})
        data = body
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif form is not None:
            data = urllib.parse.urlencode(form).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        if token is not None:
            hdrs["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method, headers=hdrs)
        try:
            with _OPENER.open(request, timeout=5) as resp:
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()

    def _json_req(self, *args: Any, **kwargs: Any) -> tuple[int, dict[str, str], dict[str, Any]]:
        status, headers, raw = self._req(*args, **kwargs)
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw.decode("utf-8", errors="replace")}
        return status, headers, parsed

    def _mcp_call(self, token: str | None, path_suffix: str = "", payload: dict[str, Any] | None = None) -> tuple[int, dict[str, str], dict[str, Any]]:
        return self._json_req(
            "POST",
            "/mcp" + path_suffix,
            json_body=payload or _mcp_initialize_body(),
            token=token,
        )

    # --- OAuth flow helpers -------------------------------------------------
    def _register(self, client_name: str = "G2Client", auth_method: str | None = "none") -> dict[str, Any]:
        payload: dict[str, Any] = {
            "redirect_uris": [REDIRECT_URI],
            "client_name": client_name,
        }
        if auth_method is not None:
            payload["token_endpoint_auth_method"] = auth_method
        status, _, data = self._json_req("POST", "/register", json_body=payload)
        self.assertEqual(status, 201, data)
        return data

    def _authorize_get(
        self,
        client_id: str,
        verifier: str,
        *,
        scope: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], str]:
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": REDIRECT_URI,
            "code_challenge": _pkce(verifier),
            "code_challenge_method": "S256",
            "state": "g2-state",
            "resource": f"{self.base_url}/mcp",
        }
        if scope is not None:
            params["scope"] = scope
        status, resp_headers, raw = self._req(
            "GET", "/oauth/authorize?" + urllib.parse.urlencode(params), headers=headers
        )
        return status, resp_headers, raw.decode("utf-8", errors="replace")

    def _approve(
        self,
        html: str,
        *,
        hub_token: str | None = None,
        decision: str = "approve",
        bot_name: str | None = "G2Bot",
        connect_mode: str | None = None,
        existing_bot_name: str | None = None,
        headers: dict[str, str] | None = None,
        include_hub_token_field: bool = True,
    ) -> tuple[int, dict[str, str], bytes]:
        match = re.search(r'name="nonce" value="([^"]+)"', html)
        self.assertIsNotNone(match, "authorize page missing nonce")
        form: dict[str, str] = {
            "nonce": match.group(1),  # type: ignore[union-attr]
            "decision": decision,
        }
        if include_hub_token_field:
            form["hub_token"] = hub_token if hub_token is not None else self.token
        if bot_name is not None:
            form["bot_name"] = bot_name
        if connect_mode is not None:
            form["connect_mode"] = connect_mode
        if existing_bot_name is not None:
            form["existing_bot_name"] = existing_bot_name
        return self._req("POST", "/oauth/authorize", form=form, headers=headers)

    def _full_flow(
        self,
        client: dict[str, Any],
        verifier: str,
        *,
        bot_name: str = "G2Bot",
        scope: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Approve + exchange; returns (code, tokens). The code is exchanged."""
        status, _, html = self._authorize_get(client["client_id"], verifier, scope=scope)
        self.assertEqual(status, 200, html)
        status, headers, _ = self._approve(html, bot_name=bot_name)
        self.assertEqual(status, 302, headers)
        location = headers.get("location", "")
        self.assertTrue(location.startswith(REDIRECT_URI), location)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query).get("code", [None])[0]
        self.assertIsNotNone(code)
        assert code is not None
        status, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, tokens)
        return code, tokens

    def _token_request(
        self,
        client: dict[str, Any],
        *,
        code: str | None = None,
        verifier: str | None = None,
        refresh_token: str | None = None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        form: dict[str, str] = {
            "grant_type": "authorization_code" if refresh_token is None else "refresh_token",
            "client_id": client["client_id"],
        }
        if code is not None:
            form["code"] = code
            form["redirect_uri"] = REDIRECT_URI
            form["code_verifier"] = verifier or ""
        if refresh_token is not None:
            form["refresh_token"] = refresh_token
        return self._json_req("POST", "/oauth/token", form=form)

    def _mint_operator_cookie(self) -> str:
        status, headers, _ = self._json_req("POST", "/api/auth/session", json_body={}, token=self.token)
        self.assertEqual(status, 200)
        set_cookie = headers.get("set-cookie", "")
        match = re.search(r"ohb_sse=([^;]+)", set_cookie)
        self.assertIsNotNone(match, f"no ohb_sse cookie in {set_cookie!r}")
        return match.group(1)  # type: ignore[union-attr]

    def _peer_id_of(self, alias_key: str) -> str:
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT id FROM peers WHERE alias_key = ?", (alias_key,)).fetchone()
        self.assertIsNotNone(row, f"peer {alias_key} not found")
        return row[0]  # type: ignore[index]

    def _count_peers(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            return int(conn.execute("SELECT COUNT(*) FROM peers").fetchone()[0])

    def _db_row(self, sql: str, params: tuple[Any, ...] = ()) -> tuple[Any, ...] | None:
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute(sql, params).fetchone()

    # --- item 1: offline_access discovery & scope preservation ---------------
    def test_offline_access_scope_requested_and_preserved(self) -> None:
        client = self._register(client_name="ScopeClient")
        verifier = "s" * 52
        code, tokens = self._full_flow(client, verifier, bot_name="ScopeBot", scope="mcp offline_access")
        self.assertEqual(tokens["scope"], "mcp offline_access", tokens)
        # Preserved on the code row and both token rows.
        code_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
        with sqlite3.connect(self.db_path) as conn:
            code_scope = conn.execute(
                "SELECT scope FROM mcp_oauth_codes WHERE code_hash = ?", (code_hash,)
            ).fetchone()[0]
            token_scopes = [
                r[0]
                for r in conn.execute(
                    "SELECT scope FROM mcp_oauth_tokens ORDER BY created_at, kind"
                ).fetchall()
            ]
        self.assertEqual(code_scope, "mcp offline_access")
        self.assertEqual(token_scopes, ["mcp offline_access", "mcp offline_access"])
        # The scoped token works on /mcp.
        status, _, mcp = self._mcp_call(tokens["access_token"])
        self.assertEqual(status, 200, mcp)
        # Refresh preserves the granted scope verbatim.
        status, _, refreshed = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 200, refreshed)
        self.assertEqual(refreshed["scope"], "mcp offline_access", refreshed)

    def test_scope_normalization_collapses_unknown_without_error(self) -> None:
        client = self._register(client_name="NormClient")
        cases = {
            "offline_access": "mcp offline_access",
            "  mcp   offline_access  ": "mcp offline_access",
            "mcp mcp offline_access offline_access": "mcp offline_access",
            "read write profile": "mcp",
            "   ": "mcp",
            "": "mcp",
        }
        for idx, (raw, expected) in enumerate(cases.items()):
            with self.subTest(scope=raw):
                verifier = f"n{idx}-" + "v" * 48
                _, tokens = self._full_flow(client, verifier, bot_name=f"NormBot{idx}", scope=raw)
                self.assertEqual(tokens["scope"], expected, (raw, tokens))

    def test_discovery_advertises_offline_access_on_all_metadata(self) -> None:
        for path in (
            "/.well-known/oauth-protected-resource",
            "/.well-known/oauth-protected-resource/mcp",
            "/.well-known/oauth-authorization-server",
            "/.well-known/openid-configuration",
        ):
            with self.subTest(path=path):
                status, _, data = self._json_req("GET", path)
                self.assertEqual(status, 200, data)
                self.assertEqual(data["scopes_supported"], ["mcp", "offline_access"], data)

    # --- item 2: immutable peer_id binding ----------------------------------
    def test_peer_id_bound_once_at_approval_and_survives_rename(self) -> None:
        client = self._register(client_name="RenameClient")
        verifier = "r" * 52
        _, tokens = self._full_flow(client, verifier, bot_name="RenameBot")
        access = tokens["access_token"]

        # The peer was created at approval and the code/token rows carry its id.
        peer_id = self._peer_id_of("renamebot")
        with sqlite3.connect(self.db_path) as conn:
            token_peers = {
                r[0]
                for r in conn.execute(
                    "SELECT peer_id FROM mcp_oauth_tokens WHERE alias = 'RenameBot'"
                ).fetchall()
            }
            code_peers = {
                r[0]
                for r in conn.execute("SELECT peer_id FROM mcp_oauth_codes WHERE alias = 'RenameBot'").fetchall()
            }
        self.assertEqual(token_peers, {peer_id})
        self.assertEqual(code_peers, {peer_id})

        status, _, mcp = self._mcp_call(access)
        self.assertEqual(status, 200, mcp)
        peers_before = self._count_peers()
        # Repeated /mcp calls never duplicate the bound peer.
        for _ in range(3):
            status, _, mcp = self._mcp_call(access)
            self.assertEqual(status, 200, mcp)
        self.assertEqual(self._count_peers(), peers_before)

        # Rename the peer: the OAuth session keeps the exact same peer id and
        # never creates a phantom duplicate.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE peers SET alias = 'RenamedBot', alias_key = 'renamedbot' WHERE id = ?", (peer_id,))
            conn.commit()
        status, _, mcp = self._mcp_call(access)
        self.assertEqual(status, 200, mcp)
        self.assertEqual(self._count_peers(), peers_before)
        self.assertEqual(self._peer_id_of("renamedbot"), peer_id)
        with sqlite3.connect(self.db_path) as conn:
            aliases = [r[0] for r in conn.execute("SELECT alias FROM peers WHERE id = ?", (peer_id,)).fetchall()]
        self.assertEqual(aliases, ["RenamedBot"])

    def test_delete_peer_cascade_revokes_oauth_zero_zombie(self) -> None:
        client = self._register(client_name="ZombieClient")
        verifier = "z" * 52
        _, tokens = self._full_flow(client, verifier, bot_name="ZombieBot")
        access = tokens["access_token"]
        peer_id = self._peer_id_of("zombiebot")
        status, _, mcp = self._mcp_call(access)
        self.assertEqual(status, 200, mcp)

        # Delete the OAuth bot: deletePeerCascade must revoke everything.
        status, _, deleted = self._json_req("DELETE", f"/api/peers/{peer_id}?force=1", token=self.token)
        self.assertEqual(status, 200, deleted)

        # Next /mcp call is 401 (token revoked by the cascade).
        status, _, body = self._mcp_call(access)
        self.assertEqual(status, 401, body)
        self.assertIn(body.get("error"), ("unauthorized", "invalid_token"), body)

        # Refresh is invalid_grant.
        status, _, err = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)

        # Zero zombie resurrection: no live peer under that name/id anymore.
        with sqlite3.connect(self.db_path) as conn:
            live = conn.execute("SELECT COUNT(*) FROM peers WHERE id = ? OR alias_key = 'zombiebot'", (peer_id,)).fetchone()[0]
            revoked = conn.execute(
                "SELECT COUNT(*) FROM mcp_oauth_tokens WHERE peer_id = ? AND revoked_at IS NOT NULL", (peer_id,)
            ).fetchone()[0]
        self.assertEqual(live, 0)
        self.assertGreaterEqual(revoked, 2)

        # Defense-in-depth: even if revocation somehow missed the rows, the
        # immutable binding must still fail closed instead of resurrecting.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE mcp_oauth_tokens SET revoked_at = NULL WHERE peer_id = ?", (peer_id,))
            conn.commit()
        status, _, body = self._mcp_call(access)
        self.assertEqual(status, 401, body)
        self.assertEqual(body.get("error"), "invalid_token", body)
        with sqlite3.connect(self.db_path) as conn:
            live = conn.execute("SELECT COUNT(*) FROM peers WHERE id = ? OR alias_key = 'zombiebot'", (peer_id,)).fetchone()[0]
        self.assertEqual(live, 0)

    def test_delete_peer_revokes_unused_auth_code(self) -> None:
        client = self._register(client_name="CodeRevokeClient")
        # First flow: tokens issued.
        _, tokens = self._full_flow(client, "c" * 52, bot_name="CodeBot")
        peer_id = self._peer_id_of("codebot")
        # Second approval bound to the SAME peer via reconnect mode, unused code.
        status, _, html = self._authorize_get(client["client_id"], "d" * 52)
        self.assertEqual(status, 200)
        status, headers, _ = self._approve(
            html,
            bot_name="CodeBot",
            connect_mode="reconnect",
            existing_bot_name="CodeBot",
        )
        self.assertEqual(status, 302, headers)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(headers["location"]).query)["code"][0]

        status, _, deleted = self._json_req("DELETE", f"/api/peers/{peer_id}?force=1", token=self.token)
        self.assertEqual(status, 200, deleted)
        # The unused code was consumed by the peer deletion: exchange fails.
        status, _, err = self._token_request(client, code=code, verifier="d" * 52)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)

    def test_legacy_null_peer_id_fails_closed_no_alias_fallback(self) -> None:
        # PR #506 blocker 2: a pre-migration row (peer_id IS NULL, alias-only)
        # must NEVER authenticate — not while the original alias peer is alive,
        # and not after that peer was deleted and the same alias was
        # re-registered by someone else. An alias string alone cannot prove the
        # current peer is the originally approved peer, so there is no
        # alias-based fallback anywhere: only a fresh OAuth re-approval works.
        client = self._register(client_name="LegacyClient")
        _, tokens = self._full_flow(client, "l" * 52, bot_name="LegacyBot")
        access = tokens["access_token"]
        old_refresh = tokens["refresh_token"]
        peer_id = self._peer_id_of("legacybot")

        # Simulate the pre-migration shape: token rows with no peer binding.
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE mcp_oauth_tokens SET peer_id = NULL WHERE alias = 'LegacyBot'")
            conn.commit()
        peers_before = self._count_peers()

        # While the original 'LegacyBot' peer is still alive: 401, and the
        # rejection must not auto-create (or touch) any peer.
        status, _, body = self._mcp_call(access)
        self.assertEqual(status, 401, body)
        self.assertIn(body.get("error"), ("unauthorized", "invalid_token"), body)
        self.assertEqual(self._count_peers(), peers_before)

        # Refresh is rejected fail-closed (400 invalid_grant) — no re-binding.
        status, _, err = self._token_request(client, refresh_token=old_refresh)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)

        # Delete the peer, then re-approve the SAME alias: this mints a fresh
        # family bound to a brand-new peer id.
        status, _, deleted = self._json_req("DELETE", f"/api/peers/{peer_id}?force=1", token=self.token)
        self.assertEqual(status, 200, deleted)
        _, new_tokens = self._full_flow(client, "m" * 52, bot_name="LegacyBot")
        new_peer_id = self._peer_id_of("legacybot")
        self.assertNotEqual(new_peer_id, peer_id)

        # The pre-migration token STILL cannot authenticate against — or be
        # refreshed onto — the recreated same-alias peer.
        status, _, body = self._mcp_call(access)
        self.assertEqual(status, 401, body)
        self.assertIn(body.get("error"), ("unauthorized", "invalid_token"), body)
        status, _, err = self._token_request(client, refresh_token=old_refresh)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)

        # The freshly approved token (bound to the new peer id) works normally.
        status, _, body = self._mcp_call(new_tokens["access_token"])
        self.assertEqual(status, 200, body)

    def test_legacy_null_peer_code_exchange_rejected_fail_closed(self) -> None:
        client = self._register(client_name="LegacyCodeClient")
        verifier = "x" * 52
        status, _, html = self._authorize_get(client["client_id"], verifier)
        self.assertEqual(status, 200, html)
        status, headers, _ = self._approve(html, bot_name="LegacyCodeBot")
        self.assertEqual(status, 302, headers)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(headers["location"]).query)["code"][0]
        # Pre-migration shape: the code row lost its peer binding.
        code_hash = hashlib.sha256(code.encode("utf-8")).hexdigest()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE mcp_oauth_codes SET peer_id = NULL WHERE code_hash = ?", (code_hash,))
            conn.commit()
        status, _, err = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)
        # No token rows were minted from the unbound code.
        with sqlite3.connect(self.db_path) as conn:
            minted = conn.execute(
                "SELECT COUNT(*) FROM mcp_oauth_tokens WHERE alias = 'LegacyCodeBot'"
            ).fetchone()[0]
        self.assertEqual(minted, 0)

    def test_bound_family_survives_reboot_and_revoked_100_by_delete_cascade(self) -> None:
        # PR #506 blockers 1+2: an active post-migration family (peer_id bound)
        # survives a reboot / idempotent re-migration cleanly, while a legacy
        # peer_id-less row is revoked BY the migration at reboot and stays dead
        # even after a same-alias peer exists again. deletePeerCascade then
        # revokes the surviving family 100%.
        client = self._register(client_name="RebootClient")
        _, tokens = self._full_flow(client, "n" * 52, bot_name="RebootBot")
        access = tokens["access_token"]
        peer_id = self._peer_id_of("rebootbot")
        status, _, mcp = self._mcp_call(access)
        self.assertEqual(status, 200, mcp)

        # A legacy pre-migration row sits alongside the bound family (simulated
        # pre-506 upgrade data: peer_id NULL, alias-only binding).
        with sqlite3.connect(self.db_path) as conn:
            legacy_row = conn.execute(
                "SELECT token_hash, kind, family_id, client_id, resource, scope, alias,"
                " token_fingerprint, hub_id, created_at, expires_at, family_expires_at"
                " FROM mcp_oauth_tokens WHERE alias = 'RebootBot' AND kind = 'access'"
            ).fetchone()
            conn.execute(
                "INSERT INTO mcp_oauth_tokens"
                " (token_hash, kind, family_id, client_id, resource, scope, alias, peer_id,"
                "  token_fingerprint, hub_id, created_at, expires_at, family_expires_at, used_at, revoked_at)"
                " VALUES (?, 'access', 'legacy_family_reboot', ?, ?, 'mcp', 'LegacyRebootBot', NULL,"
                "         ?, ?, ?, ?, NULL, NULL, NULL)",
                (
                    legacy_row[0] + "legacy",
                    legacy_row[3],
                    legacy_row[4],
                    legacy_row[7],
                    legacy_row[8],
                    legacy_row[9],
                    legacy_row[10],
                ),
            )
            conn.commit()

        # Reboot on the SAME origin so the token's resource binding stays
        # valid: the startup migration must not throw (blocker 1), must keep
        # the bound family fully intact, and must revoke the legacy row.
        reboot_port = self.port
        self._stop_broker()
        self._start_broker(port=reboot_port)
        status, _, mcp = self._mcp_call(access)
        self.assertEqual(status, 200, mcp)
        with sqlite3.connect(self.db_path) as conn:
            bound_rows = conn.execute(
                "SELECT peer_id, family_expires_at, revoked_at FROM mcp_oauth_tokens WHERE alias = 'RebootBot'"
            ).fetchall()
        self.assertGreaterEqual(len(bound_rows), 2)
        for peer, ceiling, revoked in bound_rows:
            self.assertEqual(peer, peer_id)
            self.assertIsNone(revoked)
        self.assertTrue(all(r[1] is not None for r in bound_rows))
        legacy_revoked = self._db_row(
            "SELECT revoked_at FROM mcp_oauth_tokens WHERE family_id = 'legacy_family_reboot'"
        )
        self.assertIsNotNone(legacy_revoked, "legacy peer_id-less row not revoked by reboot migration")

        # deletePeerCascade revokes 100% of the surviving bound family.
        status, _, deleted = self._json_req("DELETE", f"/api/peers/{peer_id}?force=1", token=self.token)
        self.assertEqual(status, 200, deleted)
        with sqlite3.connect(self.db_path) as conn:
            unrevoked = conn.execute(
                "SELECT COUNT(*) FROM mcp_oauth_tokens WHERE alias = 'RebootBot' AND revoked_at IS NULL"
            ).fetchone()[0]
        self.assertEqual(unrevoked, 0)
        status, _, body = self._mcp_call(access)
        self.assertEqual(status, 401, body)
        status, _, err = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)

    # --- item 3: absolute family_expires_at ceiling --------------------------
    def test_family_expires_at_hard_cap_rejects_and_revokes(self) -> None:
        client = self._register(client_name="CapClient")
        _, tokens = self._full_flow(client, "p" * 52, bot_name="CapBot")
        access = tokens["access_token"]

        # Force the family past its absolute ceiling.
        now_ms = int(time.time() * 1000)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE mcp_oauth_tokens SET family_expires_at = ? WHERE alias = 'CapBot'", (now_ms - 1000,))
            conn.commit()

        status, _, err = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)
        self.assertIn("absolute expiry ceiling", str(err.get("error_description", "")), err)
        # The whole family was revoked with the rejection.
        status, _, body = self._mcp_call(access)
        self.assertEqual(status, 401, body)

    def test_refresh_rotation_clamps_to_family_ceiling(self) -> None:
        client = self._register(client_name="ClampClient")
        _, tokens = self._full_flow(client, "q" * 52, bot_name="ClampBot")

        now_ms = int(time.time() * 1000)
        ceiling = now_ms + 3000
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE mcp_oauth_tokens SET family_expires_at = ? WHERE alias = 'ClampBot'", (ceiling,))
            conn.commit()

        status, _, refreshed = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 200, refreshed)
        # Sliding refresh can never extend past the ceiling.
        self.assertLessEqual(refreshed["expires_in"], 3, refreshed)

        # The NEW pair is clamped to the ceiling; every row of the family keeps
        # the exact original ceiling (it is preserved, never re-anchored). The
        # pre-rotation access token's own expires_at is bounded at request time
        # by the family check in validAccessToken instead.
        access_hash = hashlib.sha256(refreshed["access_token"].encode("utf-8")).hexdigest()
        refresh_hash = hashlib.sha256(refreshed["refresh_token"].encode("utf-8")).hexdigest()
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT kind, family_expires_at, expires_at FROM mcp_oauth_tokens WHERE alias = 'ClampBot'"
            ).fetchall()
            new_access = conn.execute(
                "SELECT family_expires_at, expires_at FROM mcp_oauth_tokens WHERE token_hash = ?", (access_hash,)
            ).fetchone()
            new_refresh = conn.execute(
                "SELECT family_expires_at, expires_at FROM mcp_oauth_tokens WHERE token_hash = ?", (refresh_hash,)
            ).fetchone()
        self.assertTrue(rows)
        for kind, family_expires_at, _expires_at in rows:
            self.assertEqual(family_expires_at, ceiling, (kind, family_expires_at))
        self.assertIsNotNone(new_access)
        self.assertIsNotNone(new_refresh)
        self.assertEqual(new_access[0], ceiling)
        self.assertEqual(new_access[1], ceiling, "new access token not clamped to the family ceiling")
        self.assertEqual(new_refresh[0], ceiling)
        self.assertEqual(new_refresh[1], ceiling, "new refresh token not clamped to the family ceiling")
        # The clamped access token works on /mcp.
        status, _, mcp = self._mcp_call(refreshed["access_token"])
        self.assertEqual(status, 200, mcp)

    def test_family_max_ttl_module_unit(self) -> None:
        script = r'''
import { Database } from "bun:sqlite";
import { createMcpOAuthModule } from "./broker/mcp_oauth.ts";
let clock = 1_800_000_000_000;
const db = new Database(":memory:");
const mod = createMcpOAuthModule({
  db,
  hubToken: "unit-token",
  enabled: true,
  now: () => clock,
  familyMaxTtlMs: 10_000,
  fallbackOrigin: (_req, url) => url.origin,
  resolvePeerForBinding: () => "peer-unit-1",
});
const base = "http://127.0.0.1:43210";
const url = (p) => new URL(base + p);
const call = async (p, method, body, headers = {}) => {
  const u = url(p);
  const req = new Request(u, { method, body, headers });
  const resp = await mod.handlePublicRoute(req, u.pathname, method, u);
  if (!resp) throw new Error("no response for " + p);
  return resp;
};
const formPost = (p, params) => call(p, "POST", new URLSearchParams(params).toString(), {
  "Content-Type": "application/x-www-form-urlencoded",
});
const register = async () => {
  const reg = await call("/register", "POST", JSON.stringify({
    redirect_uris: ["http://127.0.0.1:9999/cb"],
    client_name: "UnitClient",
    token_endpoint_auth_method: "none",
  }), { "Content-Type": "application/json" });
  if (reg.status !== 201) throw new Error("register " + reg.status);
  return await reg.json();
};
const crypto = await import("node:crypto");
const pkce = (v) => crypto.createHash("sha256").update(v).digest("base64url");

const client = await register();
const verifier = "u".repeat(50);
const getParams = new URLSearchParams({
  response_type: "code",
  client_id: client.client_id,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_challenge: pkce(verifier),
  code_challenge_method: "S256",
  state: "s1",
  resource: base + "/mcp",
  scope: "mcp offline_access",
});
const authResp = await call("/oauth/authorize?" + getParams.toString(), "GET", undefined);
if (authResp.status !== 200) throw new Error("authorize get " + authResp.status);
const html = await authResp.text();
const nonce = /name="nonce" value="([^"]+)"/.exec(html)?.[1];
if (!nonce) throw new Error("nonce missing");
const postResp = await formPost("/oauth/authorize", {
  nonce, hub_token: "unit-token", decision: "approve", bot_name: "UnitBot",
});
if (postResp.status !== 302) throw new Error("authorize post " + postResp.status + " " + await postResp.text());
const code = new URL(postResp.headers.get("Location")).searchParams.get("code");

// The approval bound the peer id once, stored on the code row.
const codeHash = crypto.createHash("sha256").update(code).digest("hex");
const codeRow = db.query("SELECT peer_id, scope FROM mcp_oauth_codes WHERE code_hash = ?").get(codeHash);
if (codeRow?.peer_id !== "peer-unit-1") throw new Error("code peer_id " + JSON.stringify(codeRow));
if (codeRow?.scope !== "mcp offline_access") throw new Error("code scope " + codeRow?.scope);

const t0 = clock;
const tokenResp = await formPost("/oauth/token", {
  grant_type: "authorization_code",
  code,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_verifier: verifier,
  client_id: client.client_id,
});
if (tokenResp.status !== 200) throw new Error("token " + tokenResp.status + " " + await tokenResp.text());
const tokens = await tokenResp.json();
if (tokens.scope !== "mcp offline_access") throw new Error("token scope " + tokens.scope);

// Family ceiling is fixed at the first exchange.
const famRows = db.query("SELECT kind, peer_id, family_expires_at, expires_at FROM mcp_oauth_tokens").all();
if (famRows.length !== 2) throw new Error("expected 2 token rows, got " + famRows.length);
for (const row of famRows) {
  if (row.family_expires_at !== t0 + 10_000) throw new Error("family_expires_at " + JSON.stringify(row));
  if (row.peer_id !== "peer-unit-1") throw new Error("token peer_id " + JSON.stringify(row));
  if (row.expires_at > t0 + 10_000) throw new Error("expires_at beyond ceiling " + JSON.stringify(row));
}
const accessInfo = mod.validAccessToken(tokens.access_token, base + "/mcp");
if (!accessInfo || accessInfo.peer_id !== "peer-unit-1") throw new Error("access info peer_id " + JSON.stringify(accessInfo));

// Refresh inside the family lifetime: preserved ceiling, clamped expiries.
clock = t0 + 5_000;
const refresh1 = await formPost("/oauth/token", {
  grant_type: "refresh_token", refresh_token: tokens.refresh_token, client_id: client.client_id,
});
if (refresh1.status !== 200) throw new Error("refresh inside ceiling failed: " + refresh1.status + " " + await refresh1.text());
const rotated = await refresh1.json();
if (rotated.expires_in > 5) throw new Error("expires_in not clamped: " + rotated.expires_in);
const afterRows = db.query("SELECT family_expires_at FROM mcp_oauth_tokens").all();
for (const row of afterRows) {
  if (row.family_expires_at !== t0 + 10_000) throw new Error("family ceiling not preserved " + JSON.stringify(row));
}

// A row whose expiry was not clamped (legacy/backfilled shape): the family
// check must still fire, reject with invalid_grant and revoke the family.
db.run("UPDATE mcp_oauth_tokens SET family_expires_at = ? WHERE kind = 'refresh' AND used_at IS NULL", [t0 + 6_000]);
clock = t0 + 7_000;
const refresh2 = await formPost("/oauth/token", {
  grant_type: "refresh_token", refresh_token: rotated.refresh_token, client_id: client.client_id,
});
if (refresh2.status !== 400) throw new Error("refresh past ceiling accepted: " + refresh2.status);
const errBody = await refresh2.json();
if (errBody.error !== "invalid_grant") throw new Error("error " + JSON.stringify(errBody));
const revoked = db.query("SELECT COUNT(*) AS n FROM mcp_oauth_tokens WHERE revoked_at IS NOT NULL").get();
if (revoked.n !== afterRows.length) throw new Error("family not fully revoked: " + JSON.stringify(revoked));
if (mod.validAccessToken(rotated.access_token, base + "/mcp")) throw new Error("access token survived family expiry");

// Operator listing: shape, no hashes, revoked state, zero active tokens.
const sessions = mod.listSessions();
if (sessions.length !== 1) throw new Error("sessions " + JSON.stringify(sessions));
const s = sessions[0];
for (const key of ["family_id", "client_id", "client_name", "peer_id", "alias", "scope",
                   "created_at", "expires_at", "family_expires_at", "revoked_at",
                   "active_access_count", "active_refresh_count"]) {
  if (!(key in s)) throw new Error("session field missing: " + key);
}
if (s.peer_id !== "peer-unit-1" || s.revoked_at === null || s.active_access_count !== 0) {
  throw new Error("session summary " + JSON.stringify(s));
}
if (JSON.stringify(s).includes("token_hash")) throw new Error("token_hash leaked in listing");

// revokeAllForPeer consumes an unused auth code bound to the peer.
const getParams2 = new URLSearchParams({
  response_type: "code",
  client_id: client.client_id,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_challenge: pkce(verifier),
  code_challenge_method: "S256",
  state: "s2",
  resource: base + "/mcp",
});
const authResp2 = await call("/oauth/authorize?" + getParams2.toString(), "GET", undefined);
const html2 = await authResp2.text();
const nonce2 = /name="nonce" value="([^"]+)"/.exec(html2)?.[1];
const postResp2 = await formPost("/oauth/authorize", {
  nonce: nonce2, hub_token: "unit-token", decision: "approve", bot_name: "UnitBot2",
});
const code2 = new URL(postResp2.headers.get("Location")).searchParams.get("code");
// Exchange while the code is still inside its TTL so only the revocation,
// not the 60s code TTL, explains the rejection.
const unusedBefore = db.query("SELECT COUNT(*) AS n FROM mcp_oauth_codes WHERE used_at IS NULL").get().n;
const revokedCount = mod.revokeAllForPeer("peer-unit-1", t0 + 7_500);
if (revokedCount !== unusedBefore) throw new Error("revokeAllForPeer count " + revokedCount + " vs " + unusedBefore);
const exchange2 = await formPost("/oauth/token", {
  grant_type: "authorization_code",
  code: code2,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_verifier: verifier,
  client_id: client.client_id,
});
if (exchange2.status !== 400) throw new Error("revoked code still exchangeable: " + exchange2.status);
console.log("UNIT_OK");
'''
        module_uri = (REPO_ROOT / "broker" / "mcp_oauth.ts").resolve().as_uri()
        script = script.replace('"./broker/mcp_oauth.ts"', json.dumps(module_uri))
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp) / "family_ttl_check.ts"
            script_path.write_text(script, encoding="utf-8")
            result = subprocess.run(
                ["bun", str(script_path)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("UNIT_OK", result.stdout)

    def test_exact_legacy_5b2abe67_schema_upgrade_and_double_init_idempotency(self) -> None:
        # PR #506 blocker 1 regression: upgrading a REAL legacy `5b2abe67`
        # SQLite database (exact schema: no `peer_id`, no `family_expires_at`)
        # must not crash startup with `no such column: peer_id`, must fail the
        # legacy rows closed (blocker 2), must NOT invent family ceilings for
        # unbound rows (blocker 3), and a second init must be fully idempotent
        # while preserving the existing client rows.
        script = r'''
import { Database } from "bun:sqlite";
import { createMcpOAuthModule } from "./broker/mcp_oauth.ts";
const dbPath = process.env.LEGACY_DB_PATH;
if (!dbPath) throw new Error("LEGACY_DB_PATH missing");
const T0 = 1_800_000_000_000;
const FAMILY_TTL = 90 * 24 * 60 * 60 * 1000;

// ---- the EXACT 5b2abe67 schema (no peer_id, no family_expires_at) ----
{
  const db = new Database(dbPath);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_clients (
      client_id TEXT PRIMARY KEY,
      client_secret_hash TEXT,
      client_name TEXT NOT NULL,
      redirect_uris_json TEXT NOT NULL,
      token_endpoint_auth_method TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      last_token_at INTEGER
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_authorize_requests (
      nonce_hash TEXT PRIMARY KEY,
      client_id TEXT NOT NULL,
      redirect_uri TEXT NOT NULL,
      code_challenge TEXT NOT NULL,
      code_challenge_method TEXT NOT NULL,
      resource TEXT NOT NULL,
      state TEXT NOT NULL,
      scope TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      used INTEGER NOT NULL DEFAULT 0
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_codes (
      code_hash TEXT PRIMARY KEY,
      client_id TEXT NOT NULL,
      redirect_uri TEXT NOT NULL,
      code_challenge TEXT NOT NULL,
      resource TEXT NOT NULL,
      scope TEXT NOT NULL,
      alias TEXT NOT NULL DEFAULT '',
      token_fingerprint TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      used_at INTEGER
    )
  `);
  db.run(`
    CREATE TABLE IF NOT EXISTS mcp_oauth_tokens (
      token_hash TEXT PRIMARY KEY,
      kind TEXT NOT NULL,
      family_id TEXT NOT NULL,
      client_id TEXT NOT NULL,
      resource TEXT NOT NULL,
      scope TEXT NOT NULL,
      alias TEXT NOT NULL DEFAULT '',
      token_fingerprint TEXT NOT NULL,
      hub_id TEXT NOT NULL DEFAULT 'default',
      created_at INTEGER NOT NULL,
      expires_at INTEGER NOT NULL,
      used_at INTEGER,
      revoked_at INTEGER
    )
  `);
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_family ON mcp_oauth_tokens(family_id)");
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_tokens_expires ON mcp_oauth_tokens(expires_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_codes_expires ON mcp_oauth_codes(expires_at)");
  db.run("CREATE INDEX IF NOT EXISTS idx_mcp_oauth_requests_expires ON mcp_oauth_authorize_requests(expires_at)");
  // Legacy production data: one client, one unused code, two rows in one
  // family (rotated refresh history) with DIFFERENT created_at values.
  db.run(
    `INSERT INTO mcp_oauth_clients VALUES ('legacy_client_1', NULL, 'LegacyClaude',
      '["http://127.0.0.1:9999/cb"]', 'none', 'default', ?, ?)`,
    [T0, T0],
  );
  db.run(
    `INSERT INTO mcp_oauth_codes VALUES ('legacy_code_hash_1', 'legacy_client_1',
      'http://127.0.0.1:9999/cb', 'legacy_challenge', 'http://127.0.0.1:43210/mcp', 'mcp',
      'LegacyBot', 'legacy_fingerprint', 'default', ?, ?, NULL)`,
    [T0, T0 + 60_000],
  );
  db.run(
    `INSERT INTO mcp_oauth_tokens VALUES ('legacy_access_hash_1', 'access', 'legacy_family_1',
      'legacy_client_1', 'http://127.0.0.1:43210/mcp', 'mcp', 'LegacyBot', 'legacy_fingerprint',
      'default', ?, ?, NULL, NULL)`,
    [T0, T0 + 3_600_000],
  );
  db.run(
    `INSERT INTO mcp_oauth_tokens VALUES ('legacy_refresh_hash_1', 'refresh', 'legacy_family_1',
      'legacy_client_1', 'http://127.0.0.1:43210/mcp', 'mcp', 'LegacyBot', 'legacy_fingerprint',
      'default', ?, ?, NULL, NULL)`,
    [T0 + 1_000, T0 + 30 * 24 * 3_600_000],
  );
  db.close();
}

const makeModule = (db, at) => createMcpOAuthModule({
  db,
  hubToken: "legacy-upgrade-token",
  enabled: true,
  now: () => at,
  familyMaxTtlMs: FAMILY_TTL,
  fallbackOrigin: (_req, url) => url.origin,
  resolvePeerForBinding: () => "peer-upgrade-1",
});

// ---- FIRST init on the real legacy DB: must NOT throw (blocker 1) ----
const T1 = 1_800_000_500_000;
const db1 = new Database(dbPath);
const mod1 = makeModule(db1, T1);
if (!mod1.enabled) throw new Error("module not enabled");
const tokCols = db1.query("PRAGMA table_info(mcp_oauth_tokens)").all().map((c) => c.name);
if (!tokCols.includes("peer_id") || !tokCols.includes("family_expires_at")) {
  throw new Error("token columns not migrated: " + JSON.stringify(tokCols));
}
const codeCols = db1.query("PRAGMA table_info(mcp_oauth_codes)").all().map((c) => c.name);
if (!codeCols.includes("peer_id")) throw new Error("code peer_id not migrated");
const idx = db1
  .query("SELECT name FROM sqlite_master WHERE type = 'index' AND name IN ('idx_mcp_oauth_tokens_peer', 'idx_mcp_oauth_codes_peer')")
  .all().map((r) => r.name);
if (idx.length !== 2) throw new Error("peer indexes missing: " + JSON.stringify(idx));
// Existing client rows are preserved verbatim.
const clients1 = db1.query("SELECT client_id, client_name FROM mcp_oauth_clients").all();
if (clients1.length !== 1 || clients1[0].client_id !== "legacy_client_1" || clients1[0].client_name !== "LegacyClaude") {
  throw new Error("legacy clients lost: " + JSON.stringify(clients1));
}
// Legacy tokens fail closed: revoked, no invented family ceiling, unbound.
const toks1 = db1.query("SELECT token_hash, peer_id, family_expires_at, revoked_at FROM mcp_oauth_tokens").all();
if (toks1.length !== 2) throw new Error("legacy tokens lost: " + JSON.stringify(toks1));
for (const t of toks1) {
  if (t.peer_id !== null) throw new Error("legacy token backfilled by alias: " + JSON.stringify(t));
  if (t.revoked_at !== T1) throw new Error("legacy token not revoked: " + JSON.stringify(t));
  if (t.family_expires_at !== null) throw new Error("ceiling invented for unbound row: " + JSON.stringify(t));
}
// Legacy unused code is consumed (fail closed) so it can never be exchanged.
const code1 = db1.query("SELECT peer_id, used_at FROM mcp_oauth_codes").get();
if (code1.peer_id !== null || code1.used_at !== T1) throw new Error("legacy code: " + JSON.stringify(code1));
db1.close();

// ---- SECOND init: full idempotency, nothing drifts ----
const T2 = 1_800_000_900_000;
const db2 = new Database(dbPath);
const mod2 = makeModule(db2, T2);
if (!mod2.enabled) throw new Error("module not enabled on second init");
const clients2 = db2.query("SELECT client_id FROM mcp_oauth_clients").all();
if (clients2.length !== 1) throw new Error("clients lost on re-init: " + JSON.stringify(clients2));
const toks2 = db2.query("SELECT peer_id, family_expires_at, revoked_at FROM mcp_oauth_tokens").all();
for (const t of toks2) {
  if (t.revoked_at !== T1) throw new Error("revoked_at drifted on re-init: " + JSON.stringify(t));
  if (t.family_expires_at !== null) throw new Error("ceiling invented on re-init: " + JSON.stringify(t));
}
const code2 = db2.query("SELECT used_at FROM mcp_oauth_codes").get();
if (code2.used_at !== T1) throw new Error("code used_at drifted on re-init: " + JSON.stringify(code2));

// The upgraded schema still supports the full fresh OAuth flow end to end.
const base = "http://127.0.0.1:43210";
const url = (p) => new URL(base + p);
const call = async (p, method, body, headers = {}) => {
  const u = url(p);
  const req = new Request(u, { method, body, headers });
  const resp = await mod2.handlePublicRoute(req, u.pathname, method, u);
  if (!resp) throw new Error("no response for " + p);
  return resp;
};
const reg = await call("/register", "POST", JSON.stringify({
  redirect_uris: ["http://127.0.0.1:9999/cb"],
  client_name: "UpgradedClient",
  token_endpoint_auth_method: "none",
}), { "Content-Type": "application/json" });
if (reg.status !== 201) throw new Error("register " + reg.status);
const client = await reg.json();
const crypto = await import("node:crypto");
const verifier = "y".repeat(50);
const challenge = crypto.createHash("sha256").update(verifier).digest("base64url");
const params = new URLSearchParams({
  response_type: "code",
  client_id: client.client_id,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_challenge: challenge,
  code_challenge_method: "S256",
  state: "s-up",
  resource: base + "/mcp",
});
const authResp = await call("/oauth/authorize?" + params.toString(), "GET", undefined);
if (authResp.status !== 200) throw new Error("authorize " + authResp.status);
const html = await authResp.text();
const nonce = /name="nonce" value="([^"]+)"/.exec(html)?.[1];
if (!nonce) throw new Error("nonce missing");
const postResp = await call("/oauth/authorize", "POST", new URLSearchParams({
  nonce, hub_token: "legacy-upgrade-token", decision: "approve", bot_name: "UpgradedBot",
}).toString(), { "Content-Type": "application/x-www-form-urlencoded" });
if (postResp.status !== 302) throw new Error("approve " + postResp.status + " " + await postResp.text());
const code = new URL(postResp.headers.get("Location")).searchParams.get("code");
const tokenResp = await call("/oauth/token", "POST", new URLSearchParams({
  grant_type: "authorization_code", code,
  redirect_uri: "http://127.0.0.1:9999/cb", code_verifier: verifier,
  client_id: client.client_id,
}).toString(), { "Content-Type": "application/x-www-form-urlencoded" });
if (tokenResp.status !== 200) throw new Error("token " + tokenResp.status + " " + await tokenResp.text());
const tokens = await tokenResp.json();
const info = mod2.validAccessToken(tokens.access_token, base + "/mcp");
if (!info || info.peer_id !== "peer-upgrade-1") throw new Error("post-upgrade token: " + JSON.stringify(info));
console.log("UPGRADE_OK");
'''
        module_uri = (REPO_ROOT / "broker" / "mcp_oauth.ts").resolve().as_uri()
        script = script.replace('"./broker/mcp_oauth.ts"', json.dumps(module_uri))
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp) / "legacy_upgrade_check.ts"
            script_path.write_text(script, encoding="utf-8")
            db_file = Path(tmp) / "legacy_5b2abe67.db"
            result = subprocess.run(
                ["bun", str(script_path)],
                cwd=REPO_ROOT,
                env={**os.environ, "LEGACY_DB_PATH": str(db_file)},
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("UPGRADE_OK", result.stdout)

    def test_family_expires_at_migration_family_consistent_min_created_at(self) -> None:
        # PR #506 blocker 3 regression: the family_expires_at migration must be
        # FAMILY-consistent — every row in a (hub_id, family_id) group shares
        # family_expires_at = MIN(created_at) + familyMaxTtlMs (never a
        # per-row sliding value) — while legacy peer_id-less rows fail closed
        # (revoked, no invented ceiling).
        script = r'''
import { Database } from "bun:sqlite";
import { createMcpOAuthModule } from "./broker/mcp_oauth.ts";
const dbPath = process.env.FAMILY_DB_PATH;
if (!dbPath) throw new Error("FAMILY_DB_PATH missing");
const FAM_TTL = 10_000;

const insertRow = (db, hash, family, peerId, createdAt) => db.run(
  `INSERT INTO mcp_oauth_tokens
     (token_hash, kind, family_id, client_id, resource, scope, alias, peer_id,
      token_fingerprint, hub_id, created_at, expires_at, family_expires_at, used_at, revoked_at)
   VALUES (?, 'refresh', ?, 'family_client', 'http://127.0.0.1:43210/mcp', 'mcp', 'FamilyBot', ?,
           'fp', 'default', ?, ?, NULL, NULL, NULL)`,
  [hash, family, peerId, createdAt, createdAt + 30 * 24 * 3_600_000],
);

// First init creates the current schema; then rows are inserted in the
// legacy pre-ceiling shape (family_expires_at NULL) — a rotated multi-row
// family with mixed peer bindings.
{
  const db = new Database(dbPath);
  createMcpOAuthModule({
    db, hubToken: "family-token", enabled: true, now: () => 1,
    familyMaxTtlMs: FAM_TTL, fallbackOrigin: (_req, url) => url.origin,
    resolvePeerForBinding: () => "peer-family-1",
  });
  // famA: three rotated rows, peer_id bound, different created_at.
  insertRow(db, "famA_row1", "famA", "peer-A", 1_000);
  insertRow(db, "famA_row2", "famA", "peer-A", 2_000);
  insertRow(db, "famA_row3", "famA", "peer-A", 3_000);
  // famB: legacy rows without any peer binding — must fail closed.
  insertRow(db, "famB_row1", "famB", null, 500);
  insertRow(db, "famB_row2", "famB", null, 1_500);
  // famC: mixed family — the bound row's ceiling must use the family-wide
  // MIN(created_at), including the earlier legacy row.
  insertRow(db, "famC_row1", "famC", "peer-C", 2_000);
  insertRow(db, "famC_row2", "famC", null, 700);
  db.close();
}

// Reboot: the migration runs on the pre-ceiling rows.
const db = new Database(dbPath);
createMcpOAuthModule({
  db, hubToken: "family-token", enabled: true, now: () => 1_800_000_000_000,
  familyMaxTtlMs: FAM_TTL, fallbackOrigin: (_req, url) => url.origin,
  resolvePeerForBinding: () => "peer-family-1",
});

const famA = db.query("SELECT family_expires_at, revoked_at FROM mcp_oauth_tokens WHERE family_id = 'famA'").all();
if (famA.length !== 3) throw new Error("famA rows: " + famA.length);
for (const row of famA) {
  if (row.family_expires_at !== 1_000 + FAM_TTL) {
    throw new Error("famA ceiling not MIN(created_at)+ttl on every row: " + JSON.stringify(row));
  }
  if (row.revoked_at !== null) throw new Error("bound famA rows must survive: " + JSON.stringify(row));
}

const famB = db.query("SELECT family_expires_at, revoked_at FROM mcp_oauth_tokens WHERE family_id = 'famB'").all();
if (famB.length !== 2) throw new Error("famB rows: " + famB.length);
for (const row of famB) {
  if (row.revoked_at === null) throw new Error("legacy famB rows must be revoked: " + JSON.stringify(row));
  if (row.family_expires_at !== null) {
    throw new Error("famB must fail closed without an invented ceiling: " + JSON.stringify(row));
  }
}

const famCBound = db.query(
  "SELECT family_expires_at, revoked_at FROM mcp_oauth_tokens WHERE family_id = 'famC' AND peer_id = 'peer-C'"
).all();
if (famCBound.length !== 1) throw new Error("famC bound rows: " + famCBound.length);
// MIN(created_at) across ALL rows of the family (700), not just bound rows.
if (famCBound[0].family_expires_at !== 700 + FAM_TTL) {
  throw new Error("famC ceiling must anchor at the family-wide MIN: " + JSON.stringify(famCBound[0]));
}
if (famCBound[0].revoked_at !== null) throw new Error("famC bound row must survive: " + JSON.stringify(famCBound[0]));
const famCLegacy = db.query(
  "SELECT family_expires_at, revoked_at FROM mcp_oauth_tokens WHERE family_id = 'famC' AND peer_id IS NULL"
).all();
if (famCLegacy.length !== 1 || famCLegacy[0].revoked_at === null) {
  throw new Error("famC legacy row must be revoked: " + JSON.stringify(famCLegacy));
}
console.log("FAMILY_OK");
'''
        module_uri = (REPO_ROOT / "broker" / "mcp_oauth.ts").resolve().as_uri()
        script = script.replace('"./broker/mcp_oauth.ts"', json.dumps(module_uri))
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp) / "family_ceiling_check.ts"
            script_path.write_text(script, encoding="utf-8")
            db_file = Path(tmp) / "family_ceiling.db"
            result = subprocess.run(
                ["bun", str(script_path)],
                cwd=REPO_ROOT,
                env={**os.environ, "FAMILY_DB_PATH": str(db_file)},
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FAMILY_OK", result.stdout)
    def _two_families(self) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        client = self._register(client_name="OpsClient")
        _, tokens_a = self._full_flow(client, "f" * 52, bot_name="OpsBotA")
        _, tokens_b = self._full_flow(client, "g" * 52, bot_name="OpsBotB")
        return client, tokens_a, tokens_b

    def test_operator_sessions_listing_shape_and_no_token_leak(self) -> None:
        self._two_families()
        status, _, data = self._json_req("GET", "/api/mcp/oauth/sessions", token=self.token)
        self.assertEqual(status, 200, data)
        sessions = data.get("sessions")
        self.assertIsInstance(sessions, list)
        self.assertEqual(len(sessions), 2, sessions)
        expected_fields = {
            "family_id", "client_id", "client_name", "peer_id", "alias", "scope",
            "created_at", "expires_at", "family_expires_at", "revoked_at",
            "active_access_count", "active_refresh_count",
        }
        aliases = set()
        for session in sessions:
            self.assertEqual(set(session.keys()), expected_fields, session)
            self.assertEqual(session["client_name"], "OpsClient")
            self.assertIsNone(session["revoked_at"])
            self.assertEqual(session["active_access_count"], 1, session)
            self.assertEqual(session["active_refresh_count"], 1, session)
            self.assertIsNotNone(session["peer_id"])
            self.assertIsNotNone(session["family_expires_at"])
            aliases.add(session["alias"])
        self.assertEqual(aliases, {"OpsBotA", "OpsBotB"})
        # NEVER raw tokens or token_hash.
        dump = json.dumps(data)
        self.assertNotIn("token_hash", dump)
        self.assertNotIn("mcp_at_", dump)
        self.assertNotIn("mcp_rt_", dump)
        self.assertNotIn("mcp_code_", dump)
        # No-store caching.
        status, headers, _ = self._req("GET", "/api/mcp/oauth/sessions", token=self.token)
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("cache-control"), "no-store")

    def test_operator_family_revoke_kills_tokens(self) -> None:
        client, tokens_a, tokens_b = self._two_families()
        status, _, data = self._json_req("GET", "/api/mcp/oauth/sessions", token=self.token)
        self.assertEqual(status, 200, data)
        by_alias = {s["alias"]: s for s in data["sessions"]}
        family_id = by_alias["OpsBotA"]["family_id"]

        status, _, revoked = self._json_req(
            "POST", f"/api/mcp/oauth/families/{urllib.parse.quote(family_id, safe='')}/revoke", token=self.token
        )
        self.assertEqual(status, 200, revoked)
        self.assertEqual(revoked.get("ok"), True)
        self.assertEqual(revoked.get("family_id"), family_id)
        self.assertEqual(revoked.get("revoked_count"), 2, revoked)

        # Family A is dead on /mcp and refresh; family B is untouched.
        status, _, body = self._mcp_call(tokens_a["access_token"])
        self.assertEqual(status, 401, body)
        status, _, err = self._token_request(client, refresh_token=tokens_a["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)
        status, _, mcp = self._mcp_call(tokens_b["access_token"])
        self.assertEqual(status, 200, mcp)

        # Idempotent: nothing left to revoke.
        status, _, again = self._json_req(
            "POST", f"/api/mcp/oauth/families/{urllib.parse.quote(family_id, safe='')}/revoke", token=self.token
        )
        self.assertEqual(status, 200, again)
        self.assertEqual(again.get("revoked_count"), 0, again)

        # Listing reflects the revoked family.
        status, _, data = self._json_req("GET", "/api/mcp/oauth/sessions", token=self.token)
        by_alias = {s["alias"]: s for s in data["sessions"]}
        self.assertIsNotNone(by_alias["OpsBotA"]["revoked_at"])
        self.assertEqual(by_alias["OpsBotA"]["active_access_count"], 0)
        self.assertIsNone(by_alias["OpsBotB"]["revoked_at"])

    def test_operator_peer_revoke_kills_tokens_and_codes(self) -> None:
        client = self._register(client_name="PeerRevokeClient")
        _, tokens = self._full_flow(client, "h" * 52, bot_name="PeerRevokeBot")
        peer_id = self._peer_id_of("peerrevokebot")
        # A second, unused code bound to the same peer via reconnect.
        status, _, html = self._authorize_get(client["client_id"], "i" * 52)
        self.assertEqual(status, 200)
        status, headers, _ = self._approve(
            html, bot_name="PeerRevokeBot", connect_mode="reconnect", existing_bot_name="PeerRevokeBot"
        )
        self.assertEqual(status, 302, headers)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(headers["location"]).query)["code"][0]

        status, _, revoked = self._json_req(
            "POST", f"/api/mcp/oauth/peers/{urllib.parse.quote(peer_id, safe='')}/revoke", token=self.token
        )
        self.assertEqual(status, 200, revoked)
        self.assertEqual(revoked.get("ok"), True)
        self.assertEqual(revoked.get("peer_id"), peer_id)
        # 2 tokens (access + refresh) + 1 unused auth code.
        self.assertEqual(revoked.get("revoked_count"), 3, revoked)

        status, _, body = self._mcp_call(tokens["access_token"])
        self.assertEqual(status, 401, body)
        status, _, err = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)
        status, _, err = self._token_request(client, code=code, verifier="i" * 52)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant", err)

    def test_operator_routes_reject_bot_and_human_peer_tokens(self) -> None:
        self._two_families()
        # Bot peer + token.
        status, _, reg = self._json_req(
            "POST", "/register",
            json_body={"logical_name": "Bot403", "alias": "Bot403", "pid": 51, "cwd": "/tmp", "kind": "peer", "role": "assistant"},
            token=self.token,
        )
        self.assertEqual(status, 200, reg)
        bot_token_status, _, issued = self._json_req(
            "POST", f"/api/peers/{reg['id']}/tokens", json_body={"label": "g2"}, token=self.token
        )
        self.assertEqual(bot_token_status, 201, issued)
        bot_token = issued["token"]
        # Human peer + token.
        status, _, human = self._json_req(
            "POST", "/api/peers", json_body={"alias": "Human403", "role": "human", "summary": "Human"}, token=self.token
        )
        self.assertEqual(status, 201, human)
        human_token_status, _, human_issued = self._json_req(
            "POST", f"/api/peers/{human['id']}/tokens", json_body={"label": "g2-human"}, token=self.token
        )
        self.assertEqual(human_token_status, 201, human_issued)
        human_token = human_issued["token"]

        for label, tok in (("bot", bot_token), ("human", human_token)):
            with self.subTest(caller=label):
                status, _, body = self._json_req("GET", "/api/mcp/oauth/sessions", token=tok)
                self.assertEqual(status, 403, body)
                self.assertEqual(body.get("error"), "peer_token_forbidden", body)
                status, _, body = self._json_req(
                    "POST", "/api/mcp/oauth/families/mcp_family_x/revoke", token=tok
                )
                self.assertEqual(status, 403, body)
                self.assertEqual(body.get("error"), "peer_token_forbidden", body)
                status, _, body = self._json_req(
                    "POST", "/api/mcp/oauth/peers/somepeer/revoke", token=tok
                )
                self.assertEqual(status, 403, body)
                self.assertEqual(body.get("error"), "peer_token_forbidden", body)

        # Unauthenticated callers get 401 (never a listing).
        status, _, body = self._json_req("GET", "/api/mcp/oauth/sessions", token=None)
        self.assertEqual(status, 401, body)
        # A bogus bearer is not an operator either.
        status, _, body = self._json_req("GET", "/api/mcp/oauth/sessions", token="not-a-real-token")
        self.assertEqual(status, 401, body)

    def test_operator_cookie_session_can_list_and_revoke(self) -> None:
        client, tokens_a, _ = self._two_families()
        cookie = self._mint_operator_cookie()
        cookie_headers = {"Cookie": f"ohb_sse={cookie}"}

        status, _, data = self._json_req("GET", "/api/mcp/oauth/sessions", headers=cookie_headers)
        self.assertEqual(status, 200, data)
        self.assertEqual(len(data.get("sessions", [])), 2, data)

        status, _, listing = self._json_req("GET", "/api/mcp/oauth/sessions", headers=cookie_headers)
        family_id = {s["alias"]: s for s in listing["sessions"]}["OpsBotA"]["family_id"]

        # Cookie mutations must pass the same-origin CSRF check.
        status, _, body = self._json_req(
            "POST", f"/api/mcp/oauth/families/{urllib.parse.quote(family_id, safe='')}/revoke",
            headers={**cookie_headers},
        )
        self.assertEqual(status, 403, body)  # missing Origin -> csrf_origin_required
        status, _, revoked = self._json_req(
            "POST", f"/api/mcp/oauth/families/{urllib.parse.quote(family_id, safe='')}/revoke",
            headers={**cookie_headers, "Origin": self.base_url},
        )
        self.assertEqual(status, 200, revoked)
        self.assertEqual(revoked.get("revoked_count"), 2, revoked)
        status, _, mcp = self._mcp_call(tokens_a["access_token"])
        self.assertEqual(status, 401, mcp)

    def test_operator_routes_404_when_oauth_disabled(self) -> None:
        self._stop_broker()
        self._start_broker(env_extra={"CLAUDE_PEERS_MCP_OAUTH": "0"})
        status, _, body = self._json_req("GET", "/api/mcp/oauth/sessions", token=self.token)
        self.assertEqual(status, 404, body)
        status, _, body = self._json_req(
            "POST", "/api/mcp/oauth/families/mcp_family_x/revoke", token=self.token
        )
        self.assertEqual(status, 404, body)
        status, _, body = self._json_req("POST", "/api/mcp/oauth/peers/x/revoke", token=self.token)
        self.assertEqual(status, 404, body)

    # --- item 5: operator 1-click /oauth/authorize ---------------------------
    def test_operator_cookie_one_click_authorize_without_hub_token(self) -> None:
        client = self._register(client_name="OneClickClient")
        cookie = self._mint_operator_cookie()
        verifier = "o" * 52

        status, _, html = self._authorize_get(
            client["client_id"], verifier, headers={"Cookie": f"ohb_sse={cookie}"}
        )
        self.assertEqual(status, 200, html)
        # 1-click form: no raw hub token shown or required.
        self.assertNotIn('name="hub_token"', html)
        self.assertNotIn('id="hub_token"', html)
        self.assertNotIn(self.token, html)
        self.assertIn("운영자 세션", html)
        self.assertIn('name="nonce" value="', html)

        # Approve WITHOUT any hub token in the form (same-origin enforced).
        status, headers, _ = self._approve(
            html,
            bot_name="OneClickBot",
            headers={"Cookie": f"ohb_sse={cookie}", "Origin": self.base_url},
            include_hub_token_field=False,
        )
        self.assertEqual(status, 302, headers)
        location = headers.get("location", "")
        self.assertTrue(location.startswith(REDIRECT_URI), location)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["code"][0]

        status, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, tokens)
        self.assertNotIn(self.token, json.dumps(tokens))
        status, _, mcp = self._mcp_call(tokens["access_token"])
        self.assertEqual(status, 200, mcp)
        # The bound peer exists exactly once.
        self.assertIsNotNone(self._peer_id_of("oneclickbot"))

    def test_operator_csrf_origin_mismatch_rejected_one_click(self) -> None:
        client = self._register(client_name="CsrfClient")
        cookie = self._mint_operator_cookie()
        verifier = "w" * 52
        status, _, html = self._authorize_get(
            client["client_id"], verifier, headers={"Cookie": f"ohb_sse={cookie}"}
        )
        self.assertEqual(status, 200, html)
        status, headers, raw = self._approve(
            html,
            bot_name="CsrfBot",
            headers={"Cookie": f"ohb_sse={cookie}", "Origin": "http://evil.example.test"},
            include_hub_token_field=False,
        )
        self.assertEqual(status, 403, raw)
        self.assertNotIn("location", headers)
        # No code was issued and no peer was created.
        with sqlite3.connect(self.db_path) as conn:
            codes = conn.execute("SELECT COUNT(*) FROM mcp_oauth_codes").fetchone()[0]
            peers = conn.execute("SELECT COUNT(*) FROM peers WHERE alias_key = 'csrfbot'").fetchone()[0]
        self.assertEqual(codes, 0)
        self.assertEqual(peers, 0)

    def test_unauthenticated_authorize_keeps_hub_token_form(self) -> None:
        client = self._register(client_name="SelfHostClient")
        verifier = "y" * 52
        # Fresh browser / self-hosted CLI: the hub token form is intact.
        status, _, html = self._authorize_get(client["client_id"], verifier)
        self.assertEqual(status, 200, html)
        self.assertIn('name="hub_token"', html)
        self.assertIn('id="hub_token"', html)
        self.assertIn("허브 토큰 (대시보드 접속과 동일) / Hub token (same as dashboard login)", html)

        # Submitting without the hub token (as the 1-click form would) is
        # rejected and re-renders the token form for backward compatibility.
        status, _, raw = self._approve(html, bot_name="SelfHostBot", include_hub_token_field=False)
        self.assertEqual(status, 401, raw)
        retry_html = raw.decode("utf-8", errors="replace")
        self.assertIn('name="hub_token"', retry_html)
        self.assertIn("허브 토큰이 올바르지 않습니다", retry_html)
        # No code was issued.
        with sqlite3.connect(self.db_path) as conn:
            codes = conn.execute("SELECT COUNT(*) FROM mcp_oauth_codes").fetchone()[0]
        self.assertEqual(codes, 0)

    def test_peer_stream_cookie_is_not_an_operator(self) -> None:
        client = self._register(client_name="StreamClient")
        # A peer token only mints a `stream`-scoped cookie, which must NOT
        # unlock the 1-click operator approval form.
        status, _, reg = self._json_req(
            "POST", "/register",
            json_body={"logical_name": "StreamBot", "alias": "StreamBot", "pid": 61, "cwd": "/tmp", "kind": "peer", "role": "assistant"},
            token=self.token,
        )
        self.assertEqual(status, 200, reg)
        status, _, issued = self._json_req(
            "POST", f"/api/peers/{reg['id']}/tokens", json_body={"label": "stream"}, token=self.token
        )
        self.assertEqual(status, 201, issued)
        peer_token = issued["token"]

        status, headers, _ = self._json_req("POST", "/api/auth/session", json_body={}, token=peer_token)
        self.assertEqual(status, 200)
        set_cookie = headers.get("set-cookie", "")
        match = re.search(r"ohb_sse=([^;]+)", set_cookie)
        self.assertIsNotNone(match, set_cookie)
        stream_cookie = match.group(1)  # type: ignore[union-attr]

        verifier = "t" * 52
        status, _, html = self._authorize_get(
            client["client_id"], verifier, headers={"Cookie": f"ohb_sse={stream_cookie}"}
        )
        self.assertEqual(status, 200, html)
        self.assertIn('name="hub_token"', html)
        self.assertNotIn("운영자 세션으로 로그인되어 있어", html)


if __name__ == "__main__":
    unittest.main()
