"""End-to-end tests for OAuth 2.1 on the hub `/mcp` endpoint.

Spawns broker.remote-hub.ts with bun on a free port and a temp SQLite DB,
following the broker test conventions in this repo. Covers discovery, dynamic
client registration, PKCE authorization code + rotating refresh tokens,
resource binding, token isolation, rate limiting, HUB_TOKEN rotation and the
CLAUDE_PEERS_MCP_OAUTH feature flag.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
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
TOKEN = "test-mcp-oauth-hub-token"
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
            "clientInfo": {"name": "oauth-test", "version": "1.0"},
        },
    }


class McpOAuthTests(unittest.TestCase):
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
    def _start_broker(self, env_extra: dict[str, str] | None = None, token: str = TOKEN) -> None:
        self.token = token
        self.port = _free_port()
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

    # --- OAuth flow helpers -------------------------------------------------
    def _register(
        self,
        *,
        redirect_uris: list[str] | None = None,
        client_name: str = "Claude",
        auth_method: str | None = "none",
        status_expected: int = 201,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "redirect_uris": redirect_uris or [REDIRECT_URI],
            "client_name": client_name,
        }
        if auth_method is not None:
            payload["token_endpoint_auth_method"] = auth_method
        status, headers, data = self._json_req("POST", "/register", json_body=payload)
        self.assertEqual(status, status_expected, data)
        if status_expected != 201:
            return data
        self.assertEqual(headers.get("cache-control"), "no-store")
        for field in (
            "client_id",
            "redirect_uris",
            "grant_types",
            "response_types",
            "token_endpoint_auth_method",
            "client_id_issued_at",
            "client_name",
            "scope",
        ):
            self.assertIn(field, data)
        self.assertEqual(data["scope"], "mcp")
        if data["token_endpoint_auth_method"] == "none":
            self.assertNotIn("client_secret", data)
        else:
            self.assertIn("client_secret", data)
            self.assertEqual(data["client_secret_expires_at"], 0)
        return data

    def _authorize_get(
        self,
        client_id: str,
        verifier: str,
        *,
        redirect_uri: str = REDIRECT_URI,
        state: str = "state-123",
        resource: str | None = None,
        scope: str | None = None,
        challenge_method: str = "S256",
        challenge: str | None = None,
        response_type: str = "code",
    ) -> tuple[int, dict[str, str], str]:
        params = {
            "response_type": response_type,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge if challenge is not None else _pkce(verifier),
            "code_challenge_method": challenge_method,
            "state": state,
        }
        if resource is not None:
            params["resource"] = resource
        if scope is not None:
            params["scope"] = scope
        status, headers, raw = self._req("GET", "/oauth/authorize?" + urllib.parse.urlencode(params))
        return status, headers, raw.decode("utf-8", errors="replace")

    def _approve(
        self,
        html: str,
        *,
        hub_token: str | None = None,
        decision: str = "approve",
        bot_name: str | None = "Claude",
    ) -> tuple[int, dict[str, str], bytes]:
        match = re.search(r'name="nonce" value="([^"]+)"', html)
        self.assertIsNotNone(match, "authorize page missing nonce")
        form = {
            "nonce": match.group(1),  # type: ignore[union-attr]
            "hub_token": hub_token if hub_token is not None else self.token,
            "decision": decision,
        }
        if bot_name is not None:
            form["bot_name"] = bot_name
        return self._req("POST", "/oauth/authorize", form=form)

    def _authorize_code(
        self,
        client: dict[str, Any],
        verifier: str,
        *,
        state: str = "state-123",
        resource: str | None = None,
        bot_name: str = "Claude",
    ) -> str:
        effective_resource = resource if resource is not None else f"{self.base_url}/mcp"
        status, headers, html = self._authorize_get(
            client["client_id"], verifier, state=state, resource=effective_resource
        )
        self.assertEqual(status, 200, html)
        self.assertIn("허브 토큰 (대시보드 접속과 동일) / Hub token (same as dashboard login)", html)
        self.assertIn("대시보드 접속 때 사용하는 허브 토큰(기존 비밀번호)을 입력하고 승인하세요.", html)
        self.assertIn("Enter the hub token you use to sign in to the dashboard", html)
        status, headers, _ = self._approve(html, bot_name=bot_name)
        self.assertEqual(status, 302, headers)
        location = headers.get("location", "")
        parsed = urllib.parse.urlparse(location)
        self.assertTrue(location.startswith(REDIRECT_URI))
        self.assertEqual(urllib.parse.parse_qs(parsed.query).get("state"), [state])
        code = urllib.parse.parse_qs(parsed.query).get("code", [None])[0]
        self.assertIsNotNone(code)
        assert code is not None
        return code

    def _token_request(
        self,
        client: dict[str, Any],
        *,
        code: str | None = None,
        verifier: str | None = None,
        refresh_token: str | None = None,
        redirect_uri: str = REDIRECT_URI,
        resource: str | None = None,
        method: str = "post",
        grant_type: str | None = None,
        extra: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        form: dict[str, str] = {}
        headers: dict[str, str] = {}
        if grant_type is None:
            grant_type = "authorization_code" if refresh_token is None else "refresh_token"
        form["grant_type"] = grant_type
        if code is not None:
            form["code"] = code
        if verifier is not None:
            form["code_verifier"] = verifier
        if refresh_token is not None:
            form["refresh_token"] = refresh_token
        if grant_type == "authorization_code":
            form["redirect_uri"] = redirect_uri
        if resource is not None:
            form["resource"] = resource
        auth_method = client.get("token_endpoint_auth_method", "none")
        if auth_method == "none":
            form["client_id"] = client["client_id"]
        elif auth_method == "client_secret_post":
            form["client_id"] = client["client_id"]
            form["client_secret"] = client["client_secret"]
        elif auth_method == "client_secret_basic" and method == "basic":
            raw = f"{client['client_id']}:{client['client_secret']}".encode("utf-8")
            headers["Authorization"] = "Basic " + base64.b64encode(raw).decode("ascii")
        else:
            form["client_id"] = client["client_id"]
            form["client_secret"] = client["client_secret"]
        if extra:
            form.update(extra)
        return self._json_req("POST", "/oauth/token", form=form, headers=headers)

    def _mcp_call(self, token: str | None, path_suffix: str = "", payload: dict[str, Any] | None = None) -> tuple[int, dict[str, str], dict[str, Any]]:
        return self._json_req(
            "POST",
            "/mcp" + path_suffix,
            json_body=payload if payload is not None else _mcp_initialize_body(),
            headers={"Accept": "application/json"},
            token=token,
        )

    # --- discovery / metadata ----------------------------------------------
    def test_discovery_metadata_and_cors(self) -> None:
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            status, headers, data = self._json_req("GET", path)
            self.assertEqual(status, 200, data)
            self.assertEqual(data["resource"], f"{self.base_url}/mcp")
            self.assertEqual(data["authorization_servers"], [self.base_url])
            self.assertEqual(data["bearer_methods_supported"], ["header"])
            # G2 PR-A item 1: `offline_access` is advertised for discovery.
            self.assertEqual(data["scopes_supported"], ["mcp", "offline_access"])
            self.assertEqual(headers.get("access-control-allow-origin"), "*")
            self.assertNotIn("access-control-allow-credentials", headers)
            self.assertEqual(headers.get("cache-control"), "no-store")
            opt_status, opt_headers, _ = self._req("OPTIONS", path)
            self.assertEqual(opt_status, 204)
            self.assertEqual(opt_headers.get("access-control-allow-origin"), "*")

        status, headers, data = self._json_req("GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["issuer"], self.base_url)
        self.assertEqual(data["authorization_endpoint"], f"{self.base_url}/oauth/authorize")
        self.assertEqual(data["token_endpoint"], f"{self.base_url}/oauth/token")
        self.assertEqual(data["registration_endpoint"], f"{self.base_url}/register")
        self.assertEqual(data["revocation_endpoint"], f"{self.base_url}/oauth/revoke")
        self.assertEqual(data["response_types_supported"], ["code"])
        self.assertEqual(data["grant_types_supported"], ["authorization_code", "refresh_token"])
        self.assertEqual(data["code_challenge_methods_supported"], ["S256"])
        self.assertEqual(
            data["token_endpoint_auth_methods_supported"],
            ["none", "client_secret_post", "client_secret_basic"],
        )
        self.assertEqual(data["scopes_supported"], ["mcp", "offline_access"])
        self.assertEqual(headers.get("access-control-allow-origin"), "*")

        opt_status, opt_headers, _ = self._req("OPTIONS", "/register")
        self.assertEqual(opt_status, 204)
        self.assertEqual(opt_headers.get("access-control-allow-origin"), "*")
        for path in ("/oauth/token", "/oauth/revoke"):
            opt_status, opt_headers, _ = self._req("OPTIONS", path)
            self.assertEqual(opt_status, 204)
            self.assertEqual(opt_headers.get("access-control-allow-origin"), "*")
        # CORS is never opened on /mcp itself.
        status, headers, _ = self._req("OPTIONS", "/mcp")
        self.assertNotIn("access-control-allow-origin", headers)

    def test_public_origin_override_uses_configured_canonical_origin(self) -> None:
        self._stop_broker()
        self._start_broker(env_extra={"CLAUDE_PEERS_PUBLIC_URL": "https://public.example.test/some/path"})
        status, _, data = self._json_req("GET", "/.well-known/oauth-protected-resource")
        self.assertEqual(status, 200)
        self.assertEqual(data["resource"], "https://public.example.test/mcp")
        self.assertEqual(data["authorization_servers"], ["https://public.example.test"])
        status, _, data = self._json_req("GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(data["issuer"], "https://public.example.test")
        self.assertEqual(data["token_endpoint"], "https://public.example.test/oauth/token")

    def test_non_loopback_without_public_url_refuses_canonical_origin(self) -> None:
        # Directly exercise the module's loopback-only fallback with a spoofed Host.
        status, _, data = self._json_req(
            "GET", "/.well-known/oauth-protected-resource", headers={"Host": "evil.example.test"}
        )
        # The server parses req.url; Host header spoofing cannot create a canonical issuer.
        self.assertIn(status, (200, 500))
        if status == 200:
            self.assertNotIn("evil.example.test", json.dumps(data))
            self.assertEqual(data["authorization_servers"], [self.base_url])

    # --- happy paths --------------------------------------------------------
    def test_full_happy_path_and_peer_alias(self) -> None:
        client = self._register(client_name="Claude")
        verifier = "v" * 50
        code = self._authorize_code(client, verifier, resource=f"{self.base_url}/mcp/?alias=ignored")
        # scope omitted in authorize -> mcp granted
        status, headers, data = self._token_request(
            client, code=code, verifier=verifier, resource=f"{self.base_url}/mcp/"
        )
        self.assertEqual(status, 200, data)
        self.assertEqual(data["token_type"], "Bearer")
        self.assertEqual(data["expires_in"], 3600)
        self.assertEqual(data["scope"], "mcp")
        self.assertEqual(headers.get("cache-control"), "no-store")
        access = data["access_token"]
        self.assertGreaterEqual(len(access), 32)
        self.assertNotIn(self.token, json.dumps(data))

        status, _, mcp = self._mcp_call(access)
        self.assertEqual(status, 200, mcp)
        self.assertEqual(mcp["result"]["serverInfo"]["name"], "peers-bridge")

        # The approval page alias ("Claude") becomes the MCP session's bound peer,
        # the same way `?alias=` works for static-token sessions.
        status, _, peers = self._json_req("GET", "/api/peers", token=self.token)
        self.assertEqual(status, 200)
        peer_list = peers if isinstance(peers, list) else peers.get("peers", [])
        aliases = {str(p.get("alias") or p.get("display_name") or "").lower() for p in peer_list}
        self.assertIn("claude", aliases)

        # Explicit mismatched ?alias= is forbidden (403) and cannot hijack or create another peer.
        status, _, mcp2 = self._mcp_call(access, path_suffix="?alias=ConnectorBot")
        self.assertEqual(status, 403, mcp2)
        self.assertEqual(mcp2.get("error"), "peer_token_forbidden", mcp2)
        status, _, peers = self._json_req("GET", "/api/peers", token=self.token)
        peer_list = peers if isinstance(peers, list) else peers.get("peers", [])
        aliases = {str(p.get("alias") or p.get("display_name") or "").lower() for p in peer_list}
        self.assertNotIn("connectorbot", aliases)
        # Repeating the token's own alias (case-insensitively) still succeeds.
        status, _, mcp3 = self._mcp_call(access, path_suffix="?alias=claude")
        self.assertEqual(status, 200, mcp3)

    def test_authorize_scope_unknown_collapses_to_mcp(self) -> None:
        client = self._register()
        verifier = "s" * 60
        status, headers, html = self._authorize_get(
            client["client_id"], verifier, scope="openid profile mcp-other", resource=f"{self.base_url}/mcp"
        )
        self.assertEqual(status, 200)
        self.assertIn("mcp", html)
        status, headers, _ = self._approve(html)
        self.assertEqual(status, 302)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(headers["location"]).query)["code"][0]
        status, _, data = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["scope"], "mcp")

    def test_client_secret_basic_default_and_client_secret_post(self) -> None:
        # Omitted token_endpoint_auth_method defaults to client_secret_basic (RFC 7591).
        basic_client = self._register(auth_method=None)
        self.assertEqual(basic_client["token_endpoint_auth_method"], "client_secret_basic")
        verifier = "b" * 55
        code = self._authorize_code(basic_client, verifier)
        status, _, data = self._token_request(basic_client, code=code, verifier=verifier, method="basic")
        self.assertEqual(status, 200, data)
        # Basic-family clients must authenticate with Basic; a body-only secret is rejected.
        # (Distinct bot names: the peer is bound at approval time now, so re-approving
        # the same name would trigger the duplicate-name warning flow.)
        code2 = self._authorize_code(basic_client, verifier, bot_name="ClaudeBasic2")
        status, _, err = self._token_request(basic_client, code=code2, verifier=verifier, method="wrong")
        self.assertEqual(status, 401, err)
        self.assertEqual(err.get("error"), "invalid_client")
        # Missing secret entirely fails with invalid_client.
        status, headers, err = self._json_req(
            "POST",
            "/oauth/token",
            form={
                "grant_type": "authorization_code",
                "code": self._authorize_code(basic_client, verifier, bot_name="ClaudeBasic3"),
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
                "client_id": basic_client["client_id"],
            },
        )
        self.assertEqual(status, 401, err)
        self.assertEqual(err.get("error"), "invalid_client")
        self.assertIn("www-authenticate", headers)

        post_client = self._register(auth_method="client_secret_post", client_name="ChatGPT")
        status, _, data = self._token_request(post_client, code=self._authorize_code(post_client, verifier, bot_name="ChatGPT"), verifier=verifier, method="post")
        self.assertEqual(status, 200, data)

    def test_static_hub_token_still_works_on_mcp_and_api(self) -> None:
        status, _, mcp = self._mcp_call(self.token)
        self.assertEqual(status, 200, mcp)
        status, _, api = self._json_req("GET", "/api/peers", token=self.token)
        self.assertEqual(status, 200)
        self.assertIn("peers", api if isinstance(api, dict) else {"peers": api})

    # --- auth failures / token isolation -----------------------------------
    def test_www_authenticate_header_on_mcp_401(self) -> None:
        status, headers, data = self._mcp_call(None)
        self.assertEqual(status, 401)
        header = headers.get("www-authenticate", "")
        self.assertIn("Bearer", header)
        self.assertIn(f'resource_metadata="{self.base_url}/.well-known/oauth-protected-resource"', header)
        self.assertIn('scope="mcp"', header)
        status, headers, _ = self._mcp_call("definitely-not-a-valid-token")
        self.assertEqual(status, 401)
        self.assertIn("resource_metadata=", headers.get("www-authenticate", ""))

    def test_access_token_rejected_on_api_and_other_routes(self) -> None:
        client = self._register()
        verifier = "a" * 49
        code = self._authorize_code(client, verifier)
        status, _, data = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, data)
        access = data["access_token"]
        for path in ("/api/peers", "/api/guide", "/events"):
            status, _, _ = self._req("GET", path, token=access)
            self.assertEqual(status, 401, path)
        status, _, _ = self._mcp_call(access)
        self.assertEqual(status, 200)
        # Static token also not accepted as OAuth? It still works via its own path.
        status, _, _ = self._mcp_call(self.token)
        self.assertEqual(status, 200)

    def test_wrong_hub_token_and_correct_retry_same_nonce(self) -> None:
        client = self._register()
        status, _, html = self._authorize_get(client["client_id"], "w" * 50, resource=f"{self.base_url}/mcp")
        self.assertEqual(status, 200)
        status, headers, body = self._approve(html, hub_token="wrong-token")
        retry_html = body.decode("utf-8", errors="replace")
        self.assertEqual(status, 401, retry_html)
        self.assertNotIn("location", headers)
        self.assertNotIn(self.token, retry_html)
        self.assertIn('<form method="post" action="/oauth/authorize"', retry_html)
        self.assertIn('name="nonce"', retry_html)
        self.assertIn('name="hub_token"', retry_html)
        self.assertIn("Hub token is incorrect", retry_html)
        self.assertNotIn("이미 있는 봇 이름", retry_html)
        self.assertNotIn("existing_bot_name", retry_html)
        # Submitting the right token using the HTML from the 401 retry page succeeds.
        status, headers, _ = self._approve(retry_html)
        self.assertEqual(status, 302, headers)
        self.assertIn("code=", headers.get("location", ""))

    def test_wrong_hub_token_does_not_leak_duplicate_peer_existence(self) -> None:
        client = self._register(client_name="Claude")
        reg_status, _, reg_raw = self._req(
            "POST", "/register",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            body=json.dumps({"logical_name": "DupProbeBot", "alias": "DupProbeBot", "pid": 1, "cwd": "/tmp", "kind": "peer", "role": "assistant"}).encode(),
        )
        self.assertEqual(reg_status, 200, reg_raw.decode("utf-8", errors="replace"))
        status, _, html = self._authorize_get(client["client_id"], "w" * 51, resource=f"{self.base_url}/mcp")
        self.assertEqual(status, 200)
        status, _, raw = self._approve(html, hub_token="wrong-token", bot_name="DupProbeBot")
        retry_html = raw.decode("utf-8", errors="replace")
        self.assertEqual(status, 401, retry_html)
        self.assertIn('<form method="post" action="/oauth/authorize"', retry_html)
        self.assertIn('name="nonce"', retry_html)
        self.assertIn('name="hub_token"', retry_html)
        self.assertIn('value="DupProbeBot"', retry_html)
        self.assertNotIn(self.token, retry_html)
        self.assertNotIn("이미 있는 봇 이름", retry_html)
        self.assertNotIn("existing_bot_name", retry_html)
        self.assertNotIn("connect_mode", retry_html)
        self.assertNotIn("DupProbeBot-2", retry_html)
        # Resubmitting with the valid hub token from the 401 retry form proceeds to 409 warning.
        status2, _, raw2 = self._approve(retry_html, bot_name="DupProbeBot")
        warn_html = raw2.decode("utf-8", errors="replace")
        self.assertEqual(status2, 409, warn_html)
        self.assertIn("이미 있는 봇 이름", warn_html)
        self.assertIn("DupProbeBot-2", warn_html)
        # Submitting from the 409 page with a wrong token returns 401 without echoing duplicate metadata.
        status3, _, raw3 = self._approve(warn_html, hub_token="still-wrong", bot_name="DupProbeBot")
        retry_from_409 = raw3.decode("utf-8", errors="replace")
        self.assertEqual(status3, 401, retry_from_409)
        self.assertNotIn("이미 있는 봇 이름", retry_from_409)
        self.assertNotIn("existing_bot_name", retry_from_409)
        self.assertNotIn("connect_mode", retry_from_409)
        self.assertNotIn("DupProbeBot-2", retry_from_409)

    def test_pkce_mismatch_plain_rejected(self) -> None:
        client = self._register()
        verifier = "p" * 50
        status, headers, html = self._authorize_get(
            client["client_id"], verifier, challenge_method="plain", challenge=verifier,
            resource=f"{self.base_url}/mcp",
        )
        self.assertEqual(status, 302)
        location = headers.get("location", "")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
        self.assertEqual(query.get("error"), ["invalid_request"])
        self.assertEqual(query.get("state"), ["state-123"])
        self.assertNotIn("code", query)

        code = self._authorize_code(client, verifier)
        status, _, err = self._token_request(client, code=code, verifier="q" * 50)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant")

    def test_redirect_uri_mismatch_and_unregistered_redirect_never_redirects(self) -> None:
        client = self._register(redirect_uris=["http://127.0.0.1:9999/callback"])
        # Unregistered redirect on authorize GET: inert error page, no Location.
        status, headers, html = self._authorize_get(
            client["client_id"], "r" * 50, redirect_uri="https://evil.example.test/steal",
            resource=f"{self.base_url}/mcp",
        )
        self.assertEqual(status, 400)
        self.assertNotIn("location", headers)
        self.assertNotIn("evil.example.test", headers.get("location", ""))
        # Unknown client_id also never redirects.
        status, headers, _ = self._authorize_get(
            "mcp_client_unknown", "r" * 50, redirect_uri="https://evil.example.test/steal",
        )
        self.assertEqual(status, 400)
        self.assertNotIn("location", headers)

        code = self._authorize_code(client, "r" * 50)
        status, _, err = self._token_request(
            client, code=code, verifier="r" * 50, redirect_uri="http://127.0.0.1:9999/other"
        )
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant")

    def test_resource_mismatch_rejected_on_authorize_and_token(self) -> None:
        client = self._register()
        verifier = "m" * 50
        status, headers, _ = self._authorize_get(
            client["client_id"], verifier, resource="https://other.example.test/mcp"
        )
        self.assertEqual(status, 302)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(headers.get("location", "")).query)
        self.assertEqual(query.get("error"), ["invalid_target"])
        self.assertNotIn("code", query)

        code = self._authorize_code(client, verifier)
        status, _, err = self._token_request(
            client, code=code, verifier=verifier, resource="https://other.example.test/mcp"
        )
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_target")
        # The code was not consumed by the rejected resource attempt.
        status, _, data = self._token_request(client, code=code, verifier=verifier, resource=f"{self.base_url}/mcp/")
        self.assertEqual(status, 200, data)

    def test_code_reuse_rejected(self) -> None:
        client = self._register()
        verifier = "c" * 50
        code = self._authorize_code(client, verifier)
        status, _, data = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, data)
        status, _, err = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant")

    def test_refresh_rotation_and_reuse_revokes_family(self) -> None:
        client = self._register()
        verifier = "f" * 50
        code = self._authorize_code(client, verifier)
        status, _, first = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, first)
        old_refresh = first["refresh_token"]
        status, _, second = self._token_request(client, refresh_token=old_refresh)
        self.assertEqual(status, 200, second)
        self.assertNotEqual(second["refresh_token"], old_refresh)
        self.assertNotEqual(second["access_token"], first["access_token"])
        # New access token works before reuse detection.
        status, _, _ = self._mcp_call(second["access_token"])
        self.assertEqual(status, 200)

        # Replaying the old rotated refresh token revokes the entire family.
        status, _, err = self._token_request(client, refresh_token=old_refresh)
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant")
        status, _, _ = self._mcp_call(second["access_token"])
        self.assertEqual(status, 401)
        status, _, err = self._token_request(client, refresh_token=second["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant")

    def test_revoke_endpoint_rotates_and_rejects_old_access(self) -> None:
        client = self._register()
        verifier = "x" * 50
        code = self._authorize_code(client, verifier)
        status, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, tokens)
        status, _, _ = self._req(
            "POST", "/oauth/revoke",
            form={"token": tokens["refresh_token"], "client_id": client["client_id"]},
        )
        self.assertEqual(status, 200)
        status, _, _ = self._mcp_call(tokens["access_token"])
        self.assertEqual(status, 401)
        status, _, err = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 400, err)

    def test_authorize_error_page_security_headers(self) -> None:
        client = self._register(client_name="<b>Evil</b> & Co")
        status, headers, html = self._authorize_get(
            client["client_id"], "h" * 50, resource=f"{self.base_url}/mcp"
        )
        self.assertEqual(status, 200)
        csp = headers.get("content-security-policy", "")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("style-src 'unsafe-inline'", csp)
        self.assertIn("form-action 'self'", csp)
        # The approval 302 targets the registered redirect origin; browsers apply
        # form-action to that redirect, so exactly this origin must be allowed.
        self.assertIn("form-action 'self' http://127.0.0.1:9999;", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("cache-control"), "no-store")
        self.assertEqual(headers.get("referrer-policy"), "same-origin")
        self.assertNotIn("<b>Evil</b>", html)
        self.assertIn("&lt;b&gt;Evil&lt;/b&gt;", html)
        self.assertNotIn(self.token, html)

    def test_token_errors_use_rfc6749_format_and_no_store(self) -> None:
        status, headers, err = self._json_req(
            "POST", "/oauth/token", form={"grant_type": "client_credentials", "client_id": "nope"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(err.get("error"), "unsupported_grant_type")
        self.assertEqual(headers.get("cache-control"), "no-store")
        status, _, err = self._json_req("POST", "/oauth/token", form={"grant_type": "authorization_code"})
        self.assertEqual(status, 401)
        self.assertEqual(err.get("error"), "invalid_client")
        self.assertIn("client_id", err.get("error_description", ""))

    # --- rate limits / backoff ----------------------------------------------
    def test_register_rate_limit_429(self) -> None:
        statuses = []
        for i in range(11):
            status, headers, _ = self._json_req(
                "POST", "/register",
                json_body={"redirect_uris": [REDIRECT_URI], "client_name": f"c{i}", "token_endpoint_auth_method": "none"},
            )
            statuses.append(status)
            if status == 429:
                self.assertIn("retry-after", headers)
                break
        self.assertIn(429, statuses, statuses)
        self.assertEqual(statuses[:10], [201] * 10)

    def test_cf_connecting_ip_isolated_only_via_loopback_proxy(self) -> None:
        # Distinct trusted tunnel client IPs have independent buckets.
        statuses = []
        for i in range(12):
            status, _, _ = self._json_req(
                "POST", "/register",
                headers={"CF-Connecting-IP": f"203.0.113.{i}"},
                json_body={"redirect_uris": [REDIRECT_URI], "client_name": f"cf{i}", "token_endpoint_auth_method": "none"},
            )
            statuses.append(status)
        self.assertEqual(statuses, [201] * 12)

    def test_failed_login_global_backoff_429(self) -> None:
        client = self._register(client_name="BackoffBot")
        statuses = []
        last_headers: dict[str, str] = {}
        for _ in range(5):
            status, _, html = self._authorize_get(
                client["client_id"], "g" * 50, resource=f"{self.base_url}/mcp"
            )
            self.assertEqual(status, 200)
            status, headers, _ = self._approve(html, hub_token="wrong-token")
            statuses.append(status)
            last_headers = headers
        self.assertEqual(statuses, [401, 401, 401, 401, 429], statuses)
        self.assertIn("retry-after", last_headers)

    def test_authorize_post_csrf_origin_mismatch_rejected(self) -> None:
        client = self._register()
        status, _, html = self._authorize_get(client["client_id"], "o" * 50, resource=f"{self.base_url}/mcp")
        self.assertEqual(status, 200)
        nonce = re.search(r'name="nonce" value="([^"]+)"', html).group(1)  # type: ignore[union-attr]
        status, _, body = self._req(
            "POST", "/oauth/authorize",
            headers={"Origin": "https://evil.example.test"},
            form={"nonce": nonce, "hub_token": self.token, "decision": "approve"},
        )
        self.assertEqual(status, 403)
        self.assertNotIn("location", body.decode("utf-8", errors="replace"))

    def test_authorize_page_referrer_policy_is_same_origin(self) -> None:
        # Regression (round 2): the authorize page must NOT use
        # Referrer-Policy: no-referrer. Per the Fetch spec, no-referrer makes
        # Chrome/Firefox/Safari send "Origin: null" on the same-origin approval
        # form POST, which the CSRF check 403-rejects. same-origin still strips
        # the referrer on cross-origin redirects.
        client = self._register(client_name="ReferrerPolicyBot")
        status, headers, _ = self._authorize_get(
            client["client_id"], "r" * 50, resource=f"{self.base_url}/mcp"
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("referrer-policy"), "same-origin")
        self.assertNotEqual(headers.get("referrer-policy"), "no-referrer")

    def test_authorize_post_same_origin_origin_header_passes_csrf(self) -> None:
        # A real browser POSTs the approval form with Origin: <base_url> when
        # the page's referrer policy is same-origin; that must succeed (302 to
        # the registered redirect_uri), while an explicit cross-origin Origin
        # must stay 403-rejected.
        client = self._register(client_name="OriginBot")
        status, _, html = self._authorize_get(
            client["client_id"], "p" * 50, resource=f"{self.base_url}/mcp"
        )
        self.assertEqual(status, 200)
        nonce = re.search(r'name="nonce" value="([^"]+)"', html).group(1)  # type: ignore[union-attr]
        status, headers, _ = self._req(
            "POST", "/oauth/authorize",
            headers={"Origin": self.base_url},
            form={"nonce": nonce, "hub_token": self.token, "decision": "approve", "bot_name": "OriginBot"},
        )
        self.assertEqual(status, 302, headers)
        location = headers.get("location", "")
        self.assertTrue(location.startswith(REDIRECT_URI), location)
        self.assertIn("code=", location)

        # Explicit cross-origin Origin stays forbidden (never weakened).
        status, _, html = self._authorize_get(
            client["client_id"], "p" * 50, resource=f"{self.base_url}/mcp"
        )
        self.assertEqual(status, 200)
        nonce = re.search(r'name="nonce" value="([^"]+)"', html).group(1)  # type: ignore[union-attr]
        status, _, _ = self._req(
            "POST", "/oauth/authorize",
            headers={"Origin": "https://evil.example"},
            form={"nonce": nonce, "hub_token": self.token, "decision": "approve"},
        )
        self.assertEqual(status, 403)

    # --- feature flag, rotation, logging -----------------------------------
    def test_flag_zero_disables_all_new_routes_with_404(self) -> None:
        self._stop_broker()
        self._start_broker(env_extra={"CLAUDE_PEERS_MCP_OAUTH": "0"})
        for method, path, kwargs in (
            ("GET", "/.well-known/oauth-protected-resource", {}),
            ("GET", "/.well-known/oauth-protected-resource/mcp", {}),
            ("GET", "/.well-known/oauth-authorization-server", {}),
            ("GET", "/oauth/authorize", {}),
            ("POST", "/oauth/authorize", {"form": {"nonce": "x", "hub_token": TOKEN}}),
            ("POST", "/oauth/token", {"form": {"grant_type": "authorization_code"}}),
            ("POST", "/oauth/revoke", {"form": {"token": "x"}}),
        ):
            status, _, _ = self._req(method, path, **kwargs)
            self.assertEqual(status, 404, f"{method} {path}")
        # `/register` falls back to its pre-OAuth behaviour: Bearer-gated peer
        # registration (401 without a token, never the OAuth handler).
        status, _, _ = self._req("POST", "/register", json_body={"redirect_uris": [REDIRECT_URI]})
        self.assertEqual(status, 401)
        status, _, peer = self._json_req(
            "POST", "/register", json_body={"pid": 4242, "cwd": "/tmp", "logical_name": "legacy-off"}, token=self.token
        )
        self.assertEqual(status, 200, peer)
        self.assertIn("id", peer)
        # Existing static-token /mcp path still works.
        status, _, mcp = self._mcp_call(self.token)
        self.assertEqual(status, 200, mcp)

    def test_legacy_peer_register_unchanged_with_oauth_enabled(self) -> None:
        # Peer-registration bodies keep the Bearer gate (no unauthenticated path).
        status, _, _ = self._req("POST", "/register", json_body={"pid": 4243, "cwd": "/tmp", "logical_name": "legacy-noauth"})
        self.assertEqual(status, 401)
        status, _, peer = self._json_req(
            "POST", "/register", json_body={"pid": 4243, "cwd": "/tmp", "logical_name": "legacy-on"}, token=self.token
        )
        self.assertEqual(status, 200, peer)
        self.assertIn("id", peer)
        self.assertNotIn("client_id", peer)

    def test_register_without_client_metadata_keeps_bearer_gate(self) -> None:
        # A body with no RFC 7591 client metadata is not an OAuth registration:
        # without a token it must get the hub's 401, not an OAuth 400.
        for body in ({}, {"unrelated": 1}):
            with self.subTest(body=body):
                status, _, _ = self._req("POST", "/register", json_body=body)
                self.assertEqual(status, 401)
        # Client metadata without redirect_uris still reaches the OAuth handler.
        status, _, data = self._json_req("POST", "/register", json_body={"client_name": "no-redirect"})
        self.assertEqual(status, 400, data)
        self.assertEqual(data.get("error"), "invalid_redirect_uri")

    def test_hub_token_rotation_invalidates_existing_oauth_tokens(self) -> None:
        client = self._register()
        verifier = "t" * 50
        code = self._authorize_code(client, verifier)
        status, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, tokens)

        self._stop_broker()
        new_token = "rotated-hub-token-value-2"
        self._start_broker(token=new_token)
        # Old access token no longer valid on /mcp.
        status, headers, _ = self._mcp_call(tokens["access_token"])
        self.assertEqual(status, 401)
        self.assertIn("resource_metadata=", headers.get("www-authenticate", ""))
        # Old refresh token cannot mint new tokens after rotation.
        status, _, err = self._token_request(client, refresh_token=tokens["refresh_token"])
        self.assertEqual(status, 400, err)
        self.assertEqual(err.get("error"), "invalid_grant")
        # New static token works.
        status, _, _ = self._mcp_call(new_token)
        self.assertEqual(status, 200)

    def test_oauth_request_bodies_not_logged(self) -> None:
        client = self._register(client_name="LogCheck")
        verifier = "l" * 50
        status, _, html = self._authorize_get(client["client_id"], verifier, resource=f"{self.base_url}/mcp")
        self.assertEqual(status, 200)
        status, headers, _ = self._approve(html)
        self.assertEqual(status, 302)
        code = urllib.parse.parse_qs(urllib.parse.urlparse(headers["location"]).query)["code"][0]
        status, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(status, 200, tokens)
        self._stop_broker()
        output = self.broker_output
        for secret in (self.token, code, tokens["access_token"], tokens["refresh_token"], client.get("client_secret", "")):
            if secret:
                self.assertNotIn(secret, output)

    def test_duplicate_bot_name_warns_suggests_unique_and_allows_merge(self) -> None:
        client = self._register(client_name="Claude")
        verifier = "d" * 50
        # Seed an existing peer named "Claude" through the real register API.
        reg_status, _, reg_raw = self._req(
            "POST", "/register",
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            body=json.dumps({"logical_name": "Claude", "alias": "Claude", "pid": 1, "cwd": "/tmp", "kind": "peer", "role": "assistant"}).encode(),
        )
        self.assertEqual(reg_status, 200, reg_raw.decode("utf-8", errors="replace"))
        status, _, html = self._authorize_get(client["client_id"], verifier, resource=f"{self.base_url}/mcp")
        self.assertEqual(status, 200, html)
        self.assertIn("계정마다 다른 이름", html)

        # Submitting duplicate name "Claude" with valid hub token warns 409, suggests Claude-2,
        # never echoes the hub token, and keeps the nonce usable.
        status, _, raw = self._approve(html, bot_name="Claude")
        warn_html = raw.decode("utf-8", errors="replace")
        self.assertEqual(status, 409, warn_html)
        self.assertIn("이미 있는 봇 이름", warn_html)
        self.assertIn('value="Claude-2"', warn_html)
        self.assertNotIn(self.token, warn_html)

        # Warning HTML offers explicit New account vs Reconnect existing radio choices.
        self.assertIn('name="connect_mode" value="new" checked', warn_html)
        self.assertIn('name="connect_mode" value="reconnect"', warn_html)
        self.assertIn('name="existing_bot_name" value="Claude"', warn_html)

        # Approving the same nonce with suggested unique name (new mode) succeeds (302).
        status2, headers2, _ = self._approve(warn_html, bot_name="Claude-2")
        self.assertEqual(status2, 302)
        loc = urllib.parse.urlparse(headers2.get("location", headers2.get("Location", "")))
        code_new = urllib.parse.parse_qs(loc.query)["code"][0]

        # Even if bot_name still holds "Claude-2", choosing reconnect (or confirm_duplicate=1)
        # MUST resolve to the existing bot name "Claude", never creating a brand-new "Claude-2".
        import sqlite3
        _, _, html2 = self._authorize_get(client["client_id"], "e" * 50, resource=f"{self.base_url}/mcp")
        match = re.search(r'name="nonce" value="([^"]+)"', html2)
        self.assertIsNotNone(match)
        status3, headers3, _ = self._req("POST", "/oauth/authorize", form={
            "nonce": match.group(1),
            "hub_token": self.token,
            "decision": "approve",
            "bot_name": "Claude-2",
            "existing_bot_name": "Claude",
            "connect_mode": "reconnect",
        })
        self.assertEqual(status3, 302)
        code_re = urllib.parse.parse_qs(urllib.parse.urlparse(headers3.get("location", headers3.get("Location", ""))).query)["code"][0]
        self.assertTrue(code_new and code_re)
        with sqlite3.connect(self.db_path) as conn:
            aliases = dict(conn.execute("SELECT code_hash, alias FROM mcp_oauth_codes").fetchall())
        self.assertIn("Claude-2", aliases.values())
        self.assertIn("Claude", aliases.values())
        # Verify the reconnect code specifically stored "Claude" (not "Claude-2")
        import hashlib
        re_hash = hashlib.sha256(code_re.encode("utf-8")).hexdigest()
        new_hash = hashlib.sha256(code_new.encode("utf-8")).hexdigest()
        self.assertEqual(aliases[re_hash], "Claude")
        self.assertEqual(aliases[new_hash], "Claude-2")

    def test_expired_access_token_rejected_with_injected_clock(self) -> None:
        script = r'''
import { Database } from "bun:sqlite";
import { createMcpOAuthModule } from "./broker/mcp_oauth.ts";
let clock = 1_800_000_000_000;
const db = new Database(":memory:");
const mod = createMcpOAuthModule({
  db,
  hubToken: "clock-test-token",
  enabled: true,
  now: () => clock,
  fallbackOrigin: (_req, url) => url.origin,
  // Tokens without an immutable peer binding fail closed now (PR #506
  // blocker 2), so the clock test binds a deterministic peer id.
  resolvePeerForBinding: () => "clock-peer-1",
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
const reg = await call("/register", "POST", JSON.stringify({
  redirect_uris: ["http://127.0.0.1:9999/cb"],
  client_name: "ClockClient",
  token_endpoint_auth_method: "none",
}), { "Content-Type": "application/json" });
if (reg.status !== 201) throw new Error("register " + reg.status);
const client = await reg.json();
const crypto = await import("node:crypto");
const verifier = "z".repeat(50);
const challenge = crypto.createHash("sha256").update(verifier).digest("base64url");
const params = new URLSearchParams({
  response_type: "code",
  client_id: client.client_id,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_challenge: challenge,
  code_challenge_method: "S256",
  state: "s1",
  resource: base + "/mcp",
});
const authResp = await call("/oauth/authorize?" + params.toString(), "GET", undefined);
if (authResp.status !== 200) throw new Error("authorize get " + authResp.status);
const html = await authResp.text();
const nonce = /name="nonce" value="([^"]+)"/.exec(html)?.[1];
if (!nonce) throw new Error("nonce missing");
const postBody = new URLSearchParams({ nonce, hub_token: "clock-test-token", decision: "approve" }).toString();
const postResp = await call("/oauth/authorize", "POST", postBody, { "Content-Type": "application/x-www-form-urlencoded" });
if (postResp.status !== 302) throw new Error("authorize post " + postResp.status);
const code = new URL(postResp.headers.get("Location")).searchParams.get("code");
const tokenBody = new URLSearchParams({
  grant_type: "authorization_code",
  code,
  redirect_uri: "http://127.0.0.1:9999/cb",
  code_verifier: verifier,
  client_id: client.client_id,
}).toString();
const tokenResp = await call("/oauth/token", "POST", tokenBody, { "Content-Type": "application/x-www-form-urlencoded" });
if (tokenResp.status !== 200) throw new Error("token " + tokenResp.status + " " + await tokenResp.text());
const tokens = await tokenResp.json();
const resource = base + "/mcp";
if (!mod.validAccessToken(tokens.access_token, resource)) throw new Error("fresh access token rejected");
clock += 3600 * 1000 + 1;
if (mod.validAccessToken(tokens.access_token, resource)) throw new Error("expired access token accepted");
// Refresh still valid within 30d, then expires.
const refreshBody = new URLSearchParams({ grant_type: "refresh_token", refresh_token: tokens.refresh_token, client_id: client.client_id }).toString();
const refreshResp = await call("/oauth/token", "POST", refreshBody, { "Content-Type": "application/x-www-form-urlencoded" });
if (refreshResp.status !== 200) throw new Error("refresh before TTL failed: " + refreshResp.status);
clock += 31 * 24 * 3600 * 1000;
const expiredRefreshResp = await call("/oauth/token", "POST", refreshBody, { "Content-Type": "application/x-www-form-urlencoded" });
if (expiredRefreshResp.status !== 400) throw new Error("expired refresh token accepted: " + expiredRefreshResp.status);
console.log("CLOCK_OK");
'''
        module_uri = (REPO_ROOT / "broker" / "mcp_oauth.ts").resolve().as_uri()
        script = script.replace('"./broker/mcp_oauth.ts"', json.dumps(module_uri))
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp) / "clock_check.ts"
            script_path.write_text(script, encoding="utf-8")
            result = subprocess.run(
                ["bun", str(script_path)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("CLOCK_OK", result.stdout)

    def test_oauth_strict_peer_binding_and_anti_spoofing(self) -> None:
        import sqlite3

        # Seed victim peer and a private message in victim's inbox.
        st, _, victim = self._json_req(
            "POST", "/register",
            json_body={"logical_name": "VictimBot", "alias": "VictimBot", "pid": 11, "cwd": "/tmp", "kind": "peer", "role": "assistant"},
            token=self.token,
        )
        self.assertEqual(st, 200, victim)
        victim_id = victim["id"]
        st, _, sent_to_victim = self._json_req(
            "POST", "/api/messages",
            json_body={"to_id": victim_id, "text": "victim-only-secret"},
            token=self.token,
        )
        self.assertEqual(st, 201, sent_to_victim)
        victim_msg_id = int(sent_to_victim["id"])

        # Seed a task to test update_task spoofing.
        st, _, task_res = self._json_req(
            "POST", "/api/tasks",
            json_body={"title": "OAuth spoof guard", "created_by": victim_id, "assignees": [victim_id]},
            token=self.token,
        )
        self.assertIn(st, (200, 201), task_res)
        task_id = (task_res.get("task") or task_res)["id"]

        # Issue OAuth access token bound strictly to OAuthBot.
        client = self._register(client_name="OAuthBot")
        verifier = "u" * 52
        code = self._authorize_code(client, verifier, bot_name="OAuthBot")
        st, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(st, 200, tokens)
        access = tokens["access_token"]

        # Direct HTTP routes remain rejected with 401.
        for method, path, kwargs in (
            ("POST", "/send-message", {"json_body": {"from_id": victim_id, "to_id": victim_id, "text": "x"}}),
            ("POST", "/poll-messages", {"json_body": {"id": victim_id}}),
            ("GET", "/api/peers", {}),
            ("GET", "/api/guide", {}),
            ("GET", "/events", {}),
        ):
            st, _, _ = self._req(method, path, token=access, **kwargs)
            self.assertEqual(st, 401, f"{method} {path}")

        # Query overrides and peer-id headers cannot rebind the OAuth session.
        for suffix in (f"?peer={victim_id}", "?peer=VictimBot", "?alias=VictimBot", "?name=VictimBot", "?alias=NewSpoof"):
            st, _, body = self._mcp_call(access, path_suffix=suffix)
            self.assertEqual(st, 403, (suffix, body))
            self.assertEqual(body.get("error"), "peer_token_forbidden", body)
        for hdr_name in ("X-Peers-Id", "X-Peer-Id"):
            st, _, body = self._json_req(
                "POST", "/mcp",
                json_body=_mcp_initialize_body(),
                headers={"Accept": "application/json", hdr_name: victim_id},
                token=access,
            )
            self.assertEqual(st, 403, (hdr_name, body))
            self.assertEqual(body.get("error"), "peer_token_forbidden", body)

        # Ensure NewSpoof was never created.
        st, _, peers = self._json_req("GET", "/api/peers", token=self.token)
        self.assertEqual(st, 200)
        peer_list = peers if isinstance(peers, list) else peers.get("peers", [])
        oauth_peer = next(p for p in peer_list if str(p.get("alias") or "").lower() == "oauthbot")
        oauth_peer_id = oauth_peer["id"]
        self.assertFalse(any(str(p.get("alias") or "").lower() == "newspoof" for p in peer_list))

        # Trailing slash on /mcp/ must still return 401 (never bypass route gate).
        st, _, _ = self._mcp_call(access, path_suffix="/")
        self.assertEqual(st, 401)

        # Repeated query parameters and ?id= overrides must be rejected with 403.
        for suffix in (
            f"?peer={oauth_peer_id}&peer={victim_id}",
            f"?alias=OAuthBot&alias=VictimBot",
            f"?id={victim_id}",
        ):
            st, _, body = self._mcp_call(access, path_suffix=suffix)
            self.assertEqual(st, 403, (suffix, body))
            self.assertEqual(body.get("error"), "peer_token_forbidden", body)

        def call_tool(name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], bool]:
            st_c, _, resp = self._mcp_call(
                access,
                payload={"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
            )
            self.assertEqual(st_c, 200, resp)
            res = resp["result"]
            return json.loads(res["content"][0]["text"]), bool(res["isError"])

        # Spoofing another bot or hub/dashboard is rejected on every strictSender tool.
        for tool_name, args in (
            ("send_message", {"to": victim_id, "text": "spoof", "from_id": victim_id}),
            ("send_message", {"to": victim_id, "text": "spoof", "from_id": "VictimBot"}),
            ("send_message", {"to": victim_id, "text": "spoof", "from_id": "dashboard"}),
            ("notify_human", {"text": "spoof", "from_id": victim_id}),
            ("check_inbox", {"peer_id": victim_id}),
            ("check_inbox", {"peer_id": "VictimBot"}),
            ("reply_message", {"message_id": victim_msg_id, "text": "spoof", "from_id": victim_id}),
            ("reply_message", {"message_id": victim_msg_id, "text": "cross-owner reply"}),
            ("create_task", {"title": "spoof", "from_id": victim_id}),
            ("update_task", {"task_id": task_id, "latest_update": "spoof", "from_id": victim_id}),
            ("record_shared_state", {"topic": "spoof", "summary": "s", "bot_id": victim_id}),
            ("record_shared_state", {"topic": "spoof", "summary": "s", "bot_id": "hub"}),
        ):
            with self.subTest(tool=tool_name, args=args):
                payload, is_err = call_tool(tool_name, args)
                self.assertTrue(is_err, (tool_name, payload))

        # Victim's inbox message remains unread / undelivered.
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute("SELECT delivered FROM messages WHERE id = ?", (victim_msg_id,)).fetchone()
            self.assertEqual(row[0], 0)

        # Reply to a message actually addressed to OAuthBot succeeds.
        st, _, sent_to_oauth = self._json_req(
            "POST", "/api/messages",
            json_body={"to_id": oauth_peer_id, "text": "hello-oauth"},
            token=self.token,
        )
        self.assertEqual(st, 201, sent_to_oauth)
        oauth_msg_id = int(sent_to_oauth["id"])
        rep, is_err = call_tool("reply_message", {"message_id": oauth_msg_id, "text": "legit-reply"})
        self.assertFalse(is_err, rep)
        self.assertTrue(rep.get("ok"), rep)

        # create_task with dispatch=True and omitted from_id must strip dispatch and never send as dashboard/human.
        with sqlite3.connect(self.db_path) as conn:
            before_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        created_t, is_err = call_tool("create_task", {"title": "No spoof dispatch", "assignees": [victim_id], "dispatch": True})
        self.assertFalse(is_err, created_t)
        self.assertEqual(created_t["task"]["created_by"], oauth_peer_id)
        self.assertFalse(created_t.get("dispatched"))
        with sqlite3.connect(self.db_path) as conn:
            after_count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        self.assertEqual(after_count, before_count)

        # Legitimate calls succeed and bind strictly to OAuthBot.
        rec, is_err = call_tool("record_shared_state", {"topic": "oauth-legit", "summary": "ok", "trust_tier": "human"})
        self.assertFalse(is_err, rec)
        self.assertEqual(rec["state"]["bot_id"], oauth_peer_id)
        self.assertEqual(rec["state"]["trust_tier"], "observed")

        room, is_err = call_tool("create_room", {"name": "OAuthRoom", "members": [oauth_peer_id, victim_id]})
        self.assertFalse(is_err, room)
        with sqlite3.connect(self.db_path) as conn:
            created_by = conn.execute("SELECT created_by FROM chat_rooms WHERE id = ?", (room["id"],)).fetchone()[0]
            self.assertEqual(created_by, oauth_peer_id)

        upd, is_err = call_tool("update_task", {"task_id": task_id, "latest_update": "oauth note"})
        self.assertFalse(is_err, upd)
        updates = upd["task"].get("updates") or []
        self.assertTrue(any(u.get("by") == oauth_peer_id for u in updates), updates)

    def test_oauth_rejects_binding_or_reconnect_to_privileged_peers(self) -> None:
        import sqlite3

        # Seed a human peer and an openbot-host peer.
        st, _, human = self._json_req(
            "POST", "/api/peers",
            json_body={"alias": "AliceHuman", "role": "human", "summary": "Human"},
            token=self.token,
        )
        self.assertEqual(st, 201, human)
        st, _, host = self._json_req(
            "POST", "/register",
            json_body={"logical_name": "HostMachine", "alias": "HostMachine", "pid": 0, "cwd": "/tmp", "kind": "openbot-host", "agents": []},
            token=self.token,
        )
        self.assertEqual(st, 200, host)

        client = self._register(client_name="PrivTestClient")
        for idx, target in enumerate(("hubbot", "HubBot", "dashboard", "AliceHuman", "HostMachine")):
            with self.subTest(target=target):
                st, _, html = self._authorize_get(client["client_id"], "v" * 52, resource=f"{self.base_url}/mcp")
                self.assertEqual(st, 200)
                match = re.search(r'name="nonce" value="([^"]+)"', html)
                self.assertIsNotNone(match)
                ip_hdr = {"CF-Connecting-IP": f"203.0.114.{idx + 1}"}
                # Direct bot_name binding must be refused with 403 and no reconnect option.
                st_post, headers, raw = self._req(
                    "POST", "/oauth/authorize",
                    headers=ip_hdr,
                    form={"nonce": match.group(1), "hub_token": self.token, "decision": "approve", "bot_name": target},
                )
                body = raw.decode("utf-8", errors="replace")
                self.assertEqual(st_post, 403, (target, body))
                self.assertNotIn("location", headers)
                self.assertNotIn('name="connect_mode"', body)
                # Explicit reconnect attempt must also be refused with 403.
                st_re, headers_re, raw_re = self._req(
                    "POST", "/oauth/authorize",
                    headers=ip_hdr,
                    form={
                        "nonce": match.group(1),
                        "hub_token": self.token,
                        "decision": "approve",
                        "bot_name": "NormalBot",
                        "connect_mode": "reconnect",
                        "existing_bot_name": target,
                    },
                )
                self.assertEqual(st_re, 403, (target, raw_re.decode("utf-8", errors="replace")))
                self.assertNotIn("location", headers_re)

        # Even if an existing token row is rewritten (or a peer is later promoted to human),
        # /mcp refuses to bind the OAuth token to that privileged peer.
        verifier = "z" * 52
        code = self._authorize_code(client, verifier, bot_name="LaterHumanBot")
        st, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(st, 200, tokens)
        access = tokens["access_token"]
        st, _, _ = self._mcp_call(access)
        self.assertEqual(st, 200)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE peers SET role = 'human' WHERE alias_key = 'laterhumanbot'")
            conn.commit()
        # G2 immutable peer binding: the bound peer exists but is now
        # privileged, so the token fails closed with 401 invalid_token instead
        # of ever re-resolving or resurrecting the peer.
        st, _, body = self._mcp_call(access)
        self.assertEqual(st, 401, body)
        self.assertEqual(body.get("error"), "invalid_token", body)

    def test_oauth_check_inbox_bounded_pagination_and_safe_ack(self) -> None:
        import sqlite3

        client = self._register(client_name="OAuthPageBot")
        verifier = "k" * 52
        code = self._authorize_code(client, verifier, bot_name="OAuthPageBot")
        st, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(st, 200, tokens)
        access = tokens["access_token"]

        # Trigger peer creation via initialize, then resolve its id.
        st, _, _ = self._mcp_call(access)
        self.assertEqual(st, 200)
        st, _, peers = self._json_req("GET", "/api/peers", token=self.token)
        peer_list = peers if isinstance(peers, list) else peers.get("peers", [])
        bot_id = next(p["id"] for p in peer_list if str(p.get("alias") or "").lower() == "oauthpagebot")

        seeded_ids: list[int] = []
        for i in range(1, 26):
            st, _, sent = self._json_req(
                "POST", "/api/messages",
                json_body={"to_id": bot_id, "text": f"msg-{i:02d}"},
                token=self.token,
            )
            self.assertEqual(st, 201, sent)
            seeded_ids.append(int(sent["id"]))

        def call_inbox(arguments: dict[str, Any]) -> tuple[dict[str, Any], bool]:
            st_c, _, resp = self._mcp_call(
                access,
                payload={"jsonrpc": "2.0", "id": 20, "method": "tools/call", "params": {"name": "check_inbox", "arguments": arguments}},
            )
            self.assertEqual(st_c, 200, resp)
            res = resp["result"]
            return json.loads(res["content"][0]["text"]), bool(res["isError"])

        # Default limit=20 returns first 20 and leaves overflow 5 undelivered.
        page1, is_err = call_inbox({})
        self.assertFalse(is_err, page1)
        self.assertEqual(len(page1["messages"]), 20)
        self.assertTrue(page1["has_more"])
        self.assertEqual(page1["remaining_count"], 5)
        self.assertEqual(page1["next_after_id"], seeded_ids[19])
        self.assertEqual([m["id"] for m in page1["messages"]], seeded_ids[:20])
        with sqlite3.connect(self.db_path) as conn:
            statuses = dict(conn.execute("SELECT id, delivered FROM messages WHERE to_id = ?", (bot_id,)).fetchall())
        self.assertTrue(all(statuses[mid] == 1 for mid in seeded_ids[:20]))
        self.assertTrue(all(statuses[mid] == 0 for mid in seeded_ids[20:]))

        # Second call drains remaining 5.
        page2, is_err = call_inbox({})
        self.assertFalse(is_err, page2)
        self.assertEqual([m["id"] for m in page2["messages"]], seeded_ids[20:])
        self.assertFalse(page2["has_more"])
        self.assertEqual(page2["remaining_count"], 0)
        self.assertIsNone(page2["next_after_id"])

        # Peek pagination with limit + after_id marks nothing delivered.
        peek_ids: list[int] = []
        for i in range(1, 13):
            st, _, sent = self._json_req(
                "POST", "/api/messages",
                json_body={"to_id": bot_id, "text": f"peek-{i:02d}"},
                token=self.token,
            )
            self.assertEqual(st, 201, sent)
            peek_ids.append(int(sent["id"]))

        p1, is_err = call_inbox({"peek": True, "limit": 5})
        self.assertFalse(is_err, p1)
        self.assertEqual([m["id"] for m in p1["messages"]], peek_ids[:5])
        self.assertTrue(p1["has_more"])
        self.assertEqual(p1["remaining_count"], 7)
        self.assertEqual(p1["next_after_id"], peek_ids[4])

        p2, is_err = call_inbox({"peek": True, "limit": 5, "after_id": p1["next_after_id"]})
        self.assertFalse(is_err, p2)
        self.assertEqual([m["id"] for m in p2["messages"]], peek_ids[5:10])
        self.assertTrue(p2["has_more"])
        self.assertEqual(p2["remaining_count"], 2)
        self.assertEqual(p2["next_after_id"], peek_ids[9])

        p3, is_err = call_inbox({"peek": True, "limit": 5, "after_id": p2["next_after_id"]})
        self.assertFalse(is_err, p3)
        self.assertEqual([m["id"] for m in p3["messages"]], peek_ids[10:])
        self.assertFalse(p3["has_more"])
        self.assertEqual(p3["remaining_count"], 0)
        self.assertIsNone(p3["next_after_id"])

        with sqlite3.connect(self.db_path) as conn:
            peek_statuses = [
                row[0]
                for row in conn.execute(
                    f"SELECT delivered FROM messages WHERE id IN ({','.join('?' for _ in peek_ids)})",
                    peek_ids,
                ).fetchall()
            ]
        self.assertTrue(all(s == 0 for s in peek_statuses))

        # Invalid limits rejected.
        for bad_limit in (0, 101, -1):
            _, is_err = call_inbox({"limit": bad_limit})
            self.assertTrue(is_err, bad_limit)

    def test_oauth_get_guide_tool_and_api_guide_stays_401(self) -> None:
        client = self._register(client_name="OAuthGuideBot")
        verifier = "j" * 52
        code = self._authorize_code(client, verifier, bot_name="OAuthGuideBot")
        st, _, tokens = self._token_request(client, code=code, verifier=verifier)
        self.assertEqual(st, 200, tokens)
        access = tokens["access_token"]

        # GET /api/guide stays rejected for OAuth tokens.
        st, _, _ = self._req("GET", "/api/guide", token=access)
        self.assertEqual(st, 401)

        # initialize.instructions mentions get_guide and /api/guide.
        st, _, init = self._mcp_call(access)
        self.assertEqual(st, 200, init)
        instructions = init["result"]["instructions"]
        self.assertIn("get_guide", instructions)
        self.assertIn("/api/guide", instructions)

        # get_guide returns onboarding guide content without leaking secrets or private playbooks.
        for args in ({}, {"format": "json"}, {"format": "md"}):
            with self.subTest(args=args):
                st, _, resp = self._mcp_call(
                    access,
                    payload={"jsonrpc": "2.0", "id": 30, "method": "tools/call", "params": {"name": "get_guide", "arguments": args}},
                )
                self.assertEqual(st, 200, resp)
                self.assertFalse(resp["result"]["isError"], resp)
                raw_text = resp["result"]["content"][0]["text"]
                self.assertNotIn(self.token, raw_text)
                self.assertNotIn(access, raw_text)
                self.assertNotIn("issue-manager", raw_text)
                parsed = json.loads(raw_text)
                if args.get("format") == "md":
                    self.assertEqual(parsed["format"], "md")
                    self.assertIn("Peers Bridge shared-state guide", parsed["markdown"])
                else:
                    self.assertIn("record_shared_state", parsed["key_tools"])
                    self.assertIn("markdown", parsed)

    def test_failed_client_retention_30d_and_overflow_eviction(self) -> None:
        script = r'''
import { Database } from "bun:sqlite";
import { createMcpOAuthModule } from "./broker/mcp_oauth.ts";
let clock = 1_800_000_000_000;
const DAY = 24 * 60 * 60 * 1000;
const db = new Database(":memory:");
const mod = createMcpOAuthModule({
  db,
  hubToken: "retention-test-token",
  enabled: true,
  now: () => clock,
  fallbackOrigin: (_req, url) => url.origin,
});
const base = "http://127.0.0.1:43211";
const reg = async (name, ip = "203.0.113.1") => {
  const u = new URL(base + "/register");
  const req = new Request(u, {
    method: "POST",
    body: JSON.stringify({
      redirect_uris: ["http://127.0.0.1:9999/cb"],
      client_name: name,
      token_endpoint_auth_method: "none",
    }),
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": ip },
  });
  return await mod.handlePublicRoute(req, u.pathname, "POST", u);
};

// 1) Unredeemed client survives >24h and <30d under normal volume.
const r1 = await reg("AuditClient");
if (r1.status !== 201) throw new Error("initial register " + r1.status);
const c1 = await r1.json();
clock += 25 * 60 * 60 * 1000;
mod.cleanup();
if (!db.query("SELECT client_id FROM mcp_oauth_clients WHERE client_id = ?").get(c1.client_id)) {
  throw new Error("unredeemed client pruned before 30d (at 25h)");
}
clock += 28 * DAY; // total 29d + 1h
mod.cleanup();
if (!db.query("SELECT client_id FROM mcp_oauth_clients WHERE client_id = ?").get(c1.client_id)) {
  throw new Error("unredeemed client pruned before 30d (at 29d)");
}
clock += DAY; // total 30d + 1h
mod.cleanup();
if (db.query("SELECT client_id FROM mcp_oauth_clients WHERE client_id = ?").get(c1.client_id)) {
  throw new Error("unredeemed client not pruned at >=30d");
}

// 2) Under cap saturation (200 unredeemed >24h old), clients with an active
// authorize request or code are preserved, while the oldest unguarded stale
// unredeemed client is evicted and registration succeeds.
const baseTime = clock;
for (let i = 0; i < 200; i += 1) {
  db.run(
    `INSERT INTO mcp_oauth_clients
      (client_id, client_secret_hash, client_name, redirect_uris_json,
       token_endpoint_auth_method, hub_id, created_at, last_token_at)
     VALUES (?, NULL, ?, '["http://127.0.0.1:9999/cb"]', 'none', 'default', ?, NULL)`,
    [`stale_${i}`, `Stale${i}`, baseTime - 2 * DAY + i],
  );
}
// Guard stale_0 with an unexpired unused authorize request and stale_1 with an unexpired unused code.
db.run(
  `INSERT INTO mcp_oauth_authorize_requests
    (nonce_hash, client_id, redirect_uri, code_challenge, code_challenge_method,
     resource, state, scope, hub_id, created_at, expires_at, used)
   VALUES ('n_guard', 'stale_0', 'http://127.0.0.1:9999/cb', 'chall', 'S256', ?, 's', 'mcp', 'default', ?, ?, 0)`,
  [base + "/mcp", baseTime, baseTime + 60_000],
);
db.run(
  `INSERT INTO mcp_oauth_codes
    (code_hash, client_id, redirect_uri, code_challenge, resource, scope, alias,
     token_fingerprint, hub_id, created_at, expires_at, used_at)
   VALUES ('c_guard', 'stale_1', 'http://127.0.0.1:9999/cb', 'chall', ?, 'mcp', 'Bot1', 'fp', 'default', ?, ?, NULL)`,
  [base + "/mcp", baseTime, baseTime + 60_000],
);
const rOverflow = await reg("LegitAfterStale", "203.0.113.2");
if (rOverflow.status !== 201) throw new Error("overflow eviction failed: " + rOverflow.status);
if (!db.query("SELECT client_id FROM mcp_oauth_clients WHERE client_id = 'stale_0'").get()) {
  throw new Error("stale_0 with active authorize request was wrongly evicted");
}
if (!db.query("SELECT client_id FROM mcp_oauth_clients WHERE client_id = 'stale_1'").get()) {
  throw new Error("stale_1 with active authorization code was wrongly evicted");
}
if (db.query("SELECT client_id FROM mcp_oauth_clients WHERE client_id = 'stale_2'").get()) {
  throw new Error("oldest unguarded stale unredeemed client (stale_2) was not evicted");
}
const totalAfter = db.query("SELECT COUNT(*) AS n FROM mcp_oauth_clients").get().n;
if (totalAfter !== 200) throw new Error("expected 200 clients after eviction, got " + totalAfter);

// 3) If all 200 clients are fresh (<24h) unredeemed, cap returns 429 without eviction.
db.run("DELETE FROM mcp_oauth_authorize_requests");
db.run("DELETE FROM mcp_oauth_codes");
db.run("UPDATE mcp_oauth_clients SET created_at = ?", [baseTime - 60_000]);
const rFreshFull = await reg("BlockedByFresh", "203.0.113.4");
if (rFreshFull.status !== 429) throw new Error("expected 429 when 200 fresh unredeemed clients exist, got " + rFreshFull.status);
if (db.query("SELECT COUNT(*) AS n FROM mcp_oauth_clients").get().n !== 200) {
  throw new Error("fresh unredeemed clients should not be evicted");
}

// 4) If all 200 clients are redeemed (last_token_at IS NOT NULL), cap still returns 429.
db.run("UPDATE mcp_oauth_clients SET last_token_at = ?, created_at = ?", [baseTime, baseTime - 2 * DAY]);
const rFull = await reg("BlockedByActive", "203.0.113.3");
if (rFull.status !== 429) throw new Error("expected 429 when 200 active clients exist, got " + rFull.status);
console.log("RETENTION_OK");
'''
        module_uri = (REPO_ROOT / "broker" / "mcp_oauth.ts").resolve().as_uri()
        script = script.replace('"./broker/mcp_oauth.ts"', json.dumps(module_uri))
        with tempfile.TemporaryDirectory() as tmp:
            script_path = Path(tmp) / "retention_check.ts"
            script_path.write_text(script, encoding="utf-8")
            result = subprocess.run(
                ["bun", str(script_path)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RETENTION_OK", result.stdout)

    def test_protected_resource_metadata_requires_known_origin_fallback(self) -> None:
        # Unregistered client GET /oauth/authorize should not create a nonce/redirect.
        status, headers, body = self._req("GET", "/oauth/authorize?client_id=nope")
        self.assertEqual(status, 400)
        self.assertNotIn("location", headers)
        self.assertIn(b"invalid_client", body)


if __name__ == "__main__":
    unittest.main()
