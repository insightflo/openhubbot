"""A reviewer of its own on GitHub (broker/github_reviewer.ts).

A real broker and a small GitHub that checks the app's signature, hands out
tokens and keeps what was asked of it.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from tests.test_hubbot_ops import TOKEN, HubBotOpsTestCase

HEAD = "a" * 40
REVIEW = "변경한 파일 세 개를 모두 읽었고, 되돌리는 길과 시험을 확인했습니다. 막을 문제가 없습니다."


def b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


class GitHub:
    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        subprocess.run(["openssl", "genrsa", "-traditional", "-out", "key.pem", "2048"], cwd=self.dir, check=True, capture_output=True)
        subprocess.run(["openssl", "rsa", "-in", "key.pem", "-pubout", "-out", "pub.pem"], cwd=self.dir, check=True, capture_output=True)
        self.pem = (self.dir / "key.pem").read_text()
        self.asked: list[tuple[str, str, Any]] = []
        self.pull = {"state": "open", "draft": False, "head": {"sha": HEAD}}
        self.repos = ["acme/app"]
        self.slug = "openhubbot-reviewer-x"
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: Any) -> None:
                pass

            def handle_any(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                outer.asked.append((self.command, self.path, body))
                status, answer = outer.answer(self.command, self.path.split("?")[0], self.headers.get("Authorization", ""), body)
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = handle_any

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.dir)

    def signed(self, auth: str) -> bool:
        parts = auth.removeprefix("Bearer ").split(".")
        if len(parts) != 3 or json.loads(b64(parts[1]))["iss"] != "77":
            return False
        (self.dir / "sig").write_bytes(b64(parts[2]))
        done = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", "pub.pem", "-signature", "sig"],
            cwd=self.dir, input=".".join(parts[:2]).encode(), capture_output=True)
        return done.returncode == 0

    def answer(self, method: str, path: str, auth: str, body: Any) -> tuple[int, Any]:
        if method == "POST" and path == "/app-manifests/code-12345/conversions":
            return 201, {"id": 77, "slug": self.slug, "owner": {"login": "acme"}, "pem": self.pem}
        if auth == "Bearer inst":
            if path == "/installation/repositories":
                return 200, {"repositories": [{"full_name": name} for name in self.repos]}
            if path == "/repos/acme/app/pulls/5":
                return 200, self.pull
            if path == "/repos/acme/app/pulls/5/reviews":
                return 200, {"id": 900, "html_url": "https://github.com/acme/app/pull/5#r900"}
        elif self.signed(auth):
            if path == "/app/installations":
                return 200, [{"id": 31}]
            if path == "/app/installations/31/access_tokens":
                return 201, {"token": "inst"}
            if re.fullmatch(r"/repos/[^/]+/[^/]+/installation", path) and path[7:-13] in self.repos:
                return 200, {"id": 31}
        return 404, {"message": "Not Found"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: Any) -> None:
        return None


@unittest.skipUnless(shutil.which("openssl"), "openssl is required")
class GitHubReviewerTest(HubBotOpsTestCase):
    def setUp(self) -> None:
        self.github = GitHub()
        self.addCleanup(self.github.close)
        self.env_overrides = {
            "PEERS_GITHUB_API_URL": self.github.url,
            "CLAUDE_PEERS_VAULT_ADMIN_KEY": "vault-admin-key-for-tests",
            "CLAUDE_PEERS_PUBLIC_URL": "https://hub.example",
            **getattr(self, "cf", {}),
        }
        super().setUp()
        self.reviewer = self.create_peer("Reviewer")
        self.maker = self.create_peer("Maker")

    def web(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        """From the signed-in web page."""
        def send(how: str, where: str, headers: dict[str, str], data: Any) -> tuple[int, Any, str]:
            request = urllib.request.Request(
                self.base + where, method=how, headers={"Content-Type": "application/json", **headers},
                data=None if data is None else json.dumps(data).encode())
            try:
                with urllib.request.urlopen(request, timeout=15) as reply:
                    return reply.status, json.loads(reply.read() or b"{}"), reply.headers.get("Set-Cookie") or ""
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read() or b"{}"), ""
        if not getattr(self, "cookie", ""):
            self.cookie = send("POST", "/api/auth/session", {"Authorization": f"Bearer {TOKEN}"}, {})[2].split(";")[0]
        return send(method, path, {"Cookie": self.cookie + self.signed_in(), "Origin": self.base}, body)[:2]

    def signed_in(self) -> str:
        return ""

    def come_back(self, query: str) -> tuple[int, str, str]:
        """GitHub sends the browser back: no cookie, no token."""
        try:
            with urllib.request.build_opener(NoRedirect).open(f"{self.base}/github-reviewer/{query}", timeout=15) as reply:
                return reply.status, "", reply.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get("Location") or "", error.read().decode()

    def start(self) -> tuple[str, dict[str, Any]]:
        status, payload = self.web("POST", "/api/github-reviewer/start", {"reviewers": [self.reviewer]})
        self.assertEqual(status, 200, payload)
        return payload["action"].split("state=")[1], json.loads(payload["manifest"])

    def connect(self) -> None:
        state, _ = self.start()
        self.assertEqual(self.come_back(f"created?code=code-12345&state={state}")[0], 302)

    def approve(self, bot: str, **change: Any) -> tuple[int, Any]:
        return self.request("POST", "/api/github-reviewer/approve", {
            "peer_id": bot, "repo": "acme/app", "number": 5, "head_sha": HEAD, "review": REVIEW, **change})

    def reviews(self) -> list[Any]:
        return [body for method, path, body in self.github.asked if path.endswith("/reviews")]

    def test_the_owner_makes_it_in_two_steps_and_the_key_stays_in_the_vault(self) -> None:
        state, manifest = self.start()
        self.assertEqual(manifest["default_permissions"], {"metadata": "read", "pull_requests": "write", "contents": "write"})
        self.assertEqual((manifest["public"], manifest["hook_attributes"]["active"], manifest["default_events"]), (False, False, []))
        self.assertEqual(manifest["redirect_url"], "https://hub.example/github-reviewer/created")
        self.assertLessEqual(len(manifest["name"]), 34)
        # A wrong secret, then the right one, then the same one again.
        self.assertEqual(self.come_back("created?code=code-12345&state=nope")[0], 400)
        status, where, _ = self.come_back(f"created?code=code-12345&state={state}")
        self.assertEqual((status, where), (302, "https://github.com/apps/openhubbot-reviewer-x/installations/new"))
        self.assertEqual(self.come_back(f"created?code=code-12345&state={state}")[0], 400)
        self.assertEqual(self.come_back("installed?installation_id=31")[0], 200)

        status, shown = self.web("GET", "/api/github-reviewer")
        self.assertEqual((status, shown["connected"], shown["repositories"]), (200, True, ["acme/app"]), shown)
        self.assertEqual([bot["id"] for bot in shown["reviewers"]], [self.reviewer])
        self.assertNotIn("PRIVATE", json.dumps(shown))
        with closing(sqlite3.connect(self.db_path)) as db:
            stored = json.dumps(db.execute("SELECT key, value FROM hub_settings").fetchall())
            rows = db.execute("SELECT name, allow_proxy, allow_lease, allowed_bots_json, ciphertext_b64 FROM secret_vault_entries").fetchall()
        self.assertNotIn("PRIVATE", stored)
        self.assertEqual(rows[0][:4], ("github-reviewer-key", 0, 0, "[]"))
        self.assertNotIn(self.github.pem.splitlines()[1], rows[0][4])

    def test_only_a_person_connects_changes_and_removes(self) -> None:
        for method, path, body in (
            ("POST", "start", {"reviewers": [self.maker]}), ("PUT", "reviewers", {"reviewers": [self.maker]}), ("DELETE", "", None)):
            status, payload = self.request(method, f"/api/github-reviewer/{path}".rstrip("/"), body)
            self.assertEqual((status, payload["error"]), (403, "human_only"), path)
        self.connect()
        self.assertEqual(self.web("POST", "/api/github-reviewer/start", {"reviewers": []})[0], 409)
        for bad in (["nobody"], ["hubbot"], "x", None):
            self.assertEqual(self.web("PUT", "/api/github-reviewer/reviewers", {"reviewers": bad})[0], 400, bad)
        self.assertEqual(self.web("DELETE", "/api/github-reviewer")[0], 200)
        self.assertEqual(self.web("GET", "/api/github-reviewer")[1], {"ok": True, "connected": False, "reviewers": []})
        with closing(sqlite3.connect(self.db_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM secret_vault_entries").fetchone(), (0,))

    def test_a_named_reviewer_approves_the_commit_it_read_with_a_narrow_token(self) -> None:
        self.assertEqual(self.approve(self.reviewer)[1]["error"], "not_connected")
        self.connect()
        status, payload = self.approve(self.maker)
        self.assertEqual((status, payload["error"]), (403, "not_a_reviewer"))
        status, payload = self.approve(self.reviewer)
        self.assertEqual((status, payload["review_id"]), (200, 900), payload)
        review, = self.reviews()
        self.assertEqual((review["event"], review["commit_id"]), ("APPROVE", HEAD))
        self.assertTrue(review["body"].startswith(REVIEW) and "Reviewed by Reviewer" in review["body"])
        minted = [body for _, path, body in self.github.asked if path.endswith("/access_tokens")]
        self.assertEqual(minted, [{"repositories": ["app"], "permissions": {"pull_requests": "write"}}])
        # Nothing but reviews is ever written.
        written = {path for method, path, _ in self.github.asked if method != "GET"}
        self.assertEqual(written, {"/app-manifests/code-12345/conversions", "/app/installations/31/access_tokens", "/repos/acme/app/pulls/5/reviews"})

    def test_it_refuses_what_was_not_reviewed(self) -> None:
        self.connect()
        for change, error in (
            ({"head_sha": "b" * 40}, "head_moved"), ({"head_sha": "abc123"}, "invalid_head_sha"), ({"review": "LGTM"}, "invalid_review"),
            ({"repo": "acme/other"}, "repo_not_chosen"), ({"repo": "acme/.."}, "invalid_repo"), ({"repo": "acme/app/../x"}, "invalid_repo"),
            ({"number": 0}, "invalid_number")):
            self.assertEqual(self.approve(self.reviewer, **change)[1]["error"], error, change)
        for pull in ({"state": "closed"}, {"draft": True}):
            self.github.pull = {"state": "open", "draft": False, "head": {"sha": HEAD}, **pull}
            self.assertEqual(self.approve(self.reviewer)[1]["error"], "not_open", pull)
        self.assertEqual(self.reviews(), [])

    def test_a_bot_cannot_speak_for_the_reviewer_or_reach_the_key(self) -> None:
        self.connect()
        tokens = {bot: self.request("POST", f"/api/peers/{bot}/tokens", {"label": "t"})[1]["token"] for bot in (self.reviewer, self.maker)}

        def as_bot(bot: str, path: str, body: Any, method: str = "POST") -> tuple[int, Any]:
            request = urllib.request.Request(self.base + path, method=method, data=json.dumps(body).encode(), headers={
                "Content-Type": "application/json", "Accept": "application/json, text/event-stream", "Authorization": f"Bearer {tokens[bot]}"})
            try:
                with urllib.request.urlopen(request, timeout=15) as reply:
                    return reply.status, json.loads(reply.read())
            except urllib.error.HTTPError as error:
                return error.code, json.loads(error.read())

        ask = {"repo": "acme/app", "number": 5, "head_sha": HEAD, "review": REVIEW}
        self.assertEqual(as_bot(self.maker, "/api/github-reviewer/approve", {**ask, "peer_id": self.reviewer})[0], 403)
        self.assertEqual(as_bot(self.maker, "/api/github-reviewer/approve", ask)[1]["error"], "not_a_reviewer")
        self.assertEqual(as_bot(self.maker, "/api/github-reviewer/reviewers", {"reviewers": [self.maker]}, "PUT")[0], 403)
        self.assertEqual(self.reviews(), [])
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "approve_pull_request", "arguments": ask}}
        self.assertIn("not named this bot", json.dumps(as_bot(self.maker, "/mcp", call)[1]))
        self.assertIn("900", json.dumps(as_bot(self.reviewer, "/mcp", call)[1]))
        self.assertEqual(len(self.reviews()), 1)

        # Not even the owner opens the key to a bot by accident.
        admin = {"Authorization": f"Bearer {TOKEN}", "X-Vault-Admin-Token": "vault-admin-key-for-tests", "Content-Type": "application/json"}
        with closing(sqlite3.connect(self.db_path)) as db:
            entry, = db.execute("SELECT id FROM secret_vault_entries").fetchone()
        request = urllib.request.Request(f"{self.base}/api/vault/entries/{entry}", method="PATCH", data=b'{"allow_lease": true}', headers=admin)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual((refused.exception.code, json.loads(refused.exception.read())["error"]), (409, "hub_owned"))

    def test_a_late_or_strange_answer_connects_nothing(self) -> None:
        state, _ = self.start()
        with closing(sqlite3.connect(self.db_path)) as db:
            value = json.loads(db.execute("SELECT value FROM hub_settings WHERE key = 'github_reviewer'").fetchone()[0])
            value["started"]["until"] -= 3_601_000
            db.execute("UPDATE hub_settings SET value = ? WHERE key = 'github_reviewer'", (json.dumps(value),))
            db.commit()
        self.assertEqual(self.come_back(f"created?code=code-12345&state={state}")[0], 400)
        self.github.slug = "x/../../evil"
        state, _ = self.start()
        status, where, page = self.come_back(f"created?code=code-12345&state={state}")
        self.assertEqual((status, where), (400, ""))
        self.assertIn('href="/"', page)
        self.assertFalse(self.web("GET", "/api/github-reviewer")[1]["connected"])


def cloudflare_access(keys: Path) -> dict[str, str]:
    """A hub's settings behind a Cloudflare Access whose key lies in `keys`."""
    subprocess.run(["openssl", "genrsa", "-out", "cf.pem", "2048"], cwd=keys, check=True, capture_output=True)
    modulus = subprocess.run(["openssl", "rsa", "-in", "cf.pem", "-noout", "-modulus"], cwd=keys, check=True, capture_output=True, text=True).stdout
    number = base64.urlsafe_b64encode(bytes.fromhex(modulus.strip().split("=")[1])).decode().rstrip("=")
    (keys / "jwks.json").write_text(json.dumps({"keys": [{"kid": "k", "kty": "RSA", "alg": "RS256", "use": "sig", "n": number, "e": "AQAB"}]}))
    return {
        "CLAUDE_PEERS_CF_ACCESS_TEAM_DOMAIN": "https://127.0.0.1:1", "CLAUDE_PEERS_CF_ACCESS_AUD": "aud",
        "CLAUDE_PEERS_CF_ACCESS_JWKS_FILE": str(keys / "jwks.json")}


def passport(keys: Path, **who: str) -> str:
    part = lambda value: base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    body = f"{part({'alg': 'RS256', 'kid': 'k'})}.{part({'iss': 'https://127.0.0.1:1', 'aud': ['aud'], 'exp': 4_000_000_000, **who})}"
    signature = subprocess.run(["openssl", "dgst", "-sha256", "-sign", "cf.pem"], cwd=keys, input=body.encode(), check=True, capture_output=True).stdout
    return f"{body}.{base64.urlsafe_b64encode(signature).decode().rstrip('=')}"


@unittest.skipUnless(shutil.which("openssl"), "openssl is required")
class BehindCloudflareAccessTest(GitHubReviewerTest):
    """There the owner is who signed in by e-mail. A web session made with the hub token is not enough."""

    def setUp(self) -> None:
        self.keys = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.keys)
        self.cf = cloudflare_access(self.keys)
        super().setUp()

    def signed_in(self) -> str:
        return self.extra if hasattr(self, "extra") else f"; CF_Authorization={passport(self.keys, email='owner@example.com')}"

    def test_a_session_from_the_hub_token_is_not_the_owner(self) -> None:
        for who in ("", f"; CF_Authorization={passport(self.keys, common_name='a-script')}"):
            self.extra = who
            self.assertEqual(self.web("POST", "/api/github-reviewer/start", {"reviewers": [self.reviewer]})[1]["error"], "human_only")


if __name__ == "__main__":
    unittest.main()
