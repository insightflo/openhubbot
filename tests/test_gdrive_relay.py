"""PR 1.5: Google Drive optional zero-hub-storage relay lane tests.

Covers (against broker/gdrive_relay.ts, broker/gdrive.ts, broker/vault.ts,
and a live broker.remote-hub.ts process):
  1. Default read-only OAuth (`enable_relay` omitted/false) -> relay_enabled=false,
     every /relay/* route returns 403 relay_scope_not_enabled
  2. Partial consent (`enable_relay=true` requested, Google omits `drive.file`
     or omits `scope` entirely) -> stays relay_enabled=false
  3. Opt-in `enable_relay=true` with `drive.file` granted:
     - Auto-creates single `openhubbot-relay` folder once and reuses it
     - Resumable upload streams file -> 201 `gdrive-relay` pointer
     - Zero file bytes written to SQLite or hub disk
     - Never calls Drive `/permissions` (no public/anyone sharing)
     - Rejects resumable `Location` pointing to non-pinned host (502 upstream_host_blocked)
  4. Size cap (`GOOGLE_DRIVE_RELAY_MAX_BYTES`): clamp [1 MB, 100 MB], default 25 MB;
     oversize upload returns 413 (both Content-Length and chunked stream)
  5. List files inside relay folder:
     - Optional room_id filter, rejects query injection (400)
     - Server-side containment filter drops outside/trashed/folder/shortcut items
  6. Download returns exact bytes with attachment, RFC 5987 UTF-8 filename*,
     X-Content-Type-Options: nosniff, Cache-Control: no-store; active HTML/SVG MIME
     coerced to application/octet-stream
  7. Containment enforcement on download/delete: outside, trashed, folder, shortcut
     -> 403 relay_file_forbidden (zero upstream DELETE calls)
  8. Delete removes file inside relay folder cleanly
  9. Filename sanitization (path traversal, CRLF, Unicode Korean, dots, empty)
 10. PATCH /config with custom `relay_folder_id`
 11. Re-auth without `drive.file` drops `relay_enabled` back to false and clears folder
 12. Additive ALTER TABLE migration on pre-PR-1.5 `gdrive_connections` schema
 13. Live broker.remote-hub.ts: bot and human peer tokens -> 403 peer_token_forbidden,
     unauthenticated -> 401, raw binary upload bypasses 415 gate
"""

from __future__ import annotations

import base64
import json
import os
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

REPO_ROOT = Path(__file__).resolve().parents[1]
GDRIVE_TS = json.dumps(str(REPO_ROOT / "broker" / "gdrive.ts"))
RELAY_TS = json.dumps(str(REPO_ROOT / "broker" / "gdrive_relay.ts"))
VAULT_TS = json.dumps(str(REPO_ROOT / "broker" / "vault.ts"))

HUB_TOKEN = "test-relay-hub-token-1234567890"
VAULT_ADMIN = "test-relay-vault-admin-1234567890"
VAULT_MASTER = "d" * 64
CLIENT_ID = "relay-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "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cret-999"
REFRESH_TOKEN = "1//0gRELAY-SUPER-SECRET-REFRESH-TOKEN-XYZ123456"
ACCESS_TOKEN = "ya29.RELAY-SECRET-ACCESS-TOKEN-111"

READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly openid email"
RELAY_SCOPE = "https://www.googleapis.com/auth/drive.readonly https://www.googleapis.com/auth/drive.file openid email"

FOLDER_CUSTOM_RELAY = "1CustomRelayFolder01"
FOLDER_TAGGED_RELAY = "1TaggedRelayFolder07"
FOLDER_TRASHED_TAGGED = "1TrashedTaggedFld008"
FOLDER_OUTSIDE = "1OutsideFolderID0002"
FILE_OUTSIDE = "1OutsideFileID000003"
FILE_TRASHED = "1TrashedRelayFile004"
FOLDER_SUB_IN_RELAY = "1SubfolderInRelay005"
FILE_SHORTCUT_IN_RELAY = "1ShortcutInRelay0006"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_fake_id_token(email: str) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


def _read_chunked_body(rfile) -> bytes | None:
    """Return full decoded body, or None if stream terminated before final 0-chunk."""
    out = bytearray()
    while True:
        line = rfile.readline()
        if not line:
            return None
        line = line.strip()
        if not line:
            return None
        try:
            size = int(line.split(b";", 1)[0], 16)
        except ValueError:
            return None
        if size == 0:
            rfile.readline()
            return bytes(out)
        chunk = rfile.read(size)
        if len(chunk) < size:
            return None
        out.extend(chunk)
        rfile.readline()


class MockRelayGoogleState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.granted_scope: str | None = RELAY_SCOPE
        self.account_email: str = "ceo@gmail.com"
        self.evil_location: str | None = None
        self.put_status_override: int | None = None
        self.folder_create_count = 0
        self.permission_calls = 0
        self.cancelled_sessions = 0
        self.delete_calls: list[str] = []
        self.list_queries: list[str] = []
        self.resumable_sessions: dict[str, dict] = {}
        self.next_id = 100
        self.files: dict[str, dict] = {
            FOLDER_CUSTOM_RELAY: {
                "id": FOLDER_CUSTOM_RELAY,
                "name": "my-custom-relay",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": False,
                "appProperties": {},
                "webViewLink": "https://drive.google.com/drive/folders/custom",
            },
            FOLDER_TAGGED_RELAY: {
                "id": FOLDER_TAGGED_RELAY,
                "name": "my-tagged-relay",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": False,
                "appProperties": {"openhubbot_relay": "1"},
                "webViewLink": "https://drive.google.com/drive/folders/tagged",
            },
            FOLDER_TRASHED_TAGGED: {
                "id": FOLDER_TRASHED_TAGGED,
                "name": "old-tagged-relay",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": True,
                "appProperties": {"openhubbot_relay": "1"},
            },
            FOLDER_OUTSIDE: {
                "id": FOLDER_OUTSIDE,
                "name": "OutsideSecret",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": False,
                "appProperties": {},
            },
            FILE_OUTSIDE: {
                "id": FILE_OUTSIDE,
                "name": "secret.txt",
                "mimeType": "text/plain",
                "size": "16",
                "parents": [FOLDER_OUTSIDE],
                "trashed": False,
                "appProperties": {},
                "content": b"TOP-SECRET-VALUE",
            },
        }

    def alloc_id(self, prefix: str) -> str:
        self.next_id += 1
        return f"{prefix}{self.next_id:012d}"


def _make_mock_relay_server(state: MockRelayGoogleState) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _read_body(self) -> bytes | None:
            te = (self.headers.get("Transfer-Encoding") or "").lower()
            if "chunked" in te:
                return _read_chunked_body(self.rfile)
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return b""
            data = self.rfile.read(length)
            if len(data) < length:
                return None
            return data

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            raw = self._read_body()
            if raw is None:
                return

            if parsed.path.endswith("/permissions"):
                with state.lock:
                    state.permission_calls += 1
                self._send_json(403, {"error": "permissions_forbidden"})
                return

            if parsed.path == "/token":
                form = dict(urllib.parse.parse_qsl(raw.decode("utf-8")))
                grant = form.get("grant_type")
                if grant == "authorization_code":
                    payload = {
                        "access_token": ACCESS_TOKEN,
                        "refresh_token": REFRESH_TOKEN,
                        "expires_in": 3600,
                        "token_type": "Bearer",
                        "id_token": _make_fake_id_token("ceo@gmail.com"),
                    }
                    with state.lock:
                        email = state.account_email
                        if state.granted_scope is not None:
                            payload["scope"] = state.granted_scope
                    payload["id_token"] = _make_fake_id_token(email)
                    self._send_json(200, payload)
                    return
                if grant == "refresh_token":
                    self._send_json(200, {
                        "access_token": ACCESS_TOKEN,
                        "expires_in": 3600,
                        "token_type": "Bearer",
                    })
                    return
                self._send_json(400, {"error": "unsupported_grant_type"})
                return

            if parsed.path == "/revoke":
                self._send_json(200, {})
                return

            if parsed.path == "/drive/v3/files":
                meta = json.loads(raw.decode("utf-8"))
                with state.lock:
                    fid = state.alloc_id("1RelayFld")
                    if meta.get("mimeType") == "application/vnd.google-apps.folder":
                        state.folder_create_count += 1
                    item = {
                        "id": fid,
                        "name": meta.get("name", ""),
                        "mimeType": meta.get("mimeType", "application/vnd.google-apps.folder"),
                        "parents": meta.get("parents", []),
                        "trashed": False,
                        "appProperties": meta.get("appProperties", {}),
                        "webViewLink": f"https://drive.google.com/drive/folders/{fid}",
                        "createdTime": "2026-12-25T14:00:00Z",
                        "modifiedTime": "2026-12-25T14:00:00Z",
                    }
                    state.files[fid] = item
                self._send_json(200, item)
                return

            if parsed.path == "/upload/drive/v3/files" and qs.get("uploadType", [""])[0] == "resumable":
                meta = json.loads(raw.decode("utf-8"))
                with state.lock:
                    if state.evil_location:
                        loc = state.evil_location
                        self.send_response(200)
                        self.send_header("Location", loc)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    sid = f"sess_{state.alloc_id('S')}"
                    state.resumable_sessions[sid] = {
                        "meta": meta,
                        "content_type": self.headers.get("X-Upload-Content-Type") or "application/octet-stream",
                    }
                loc = f"http://127.0.0.1:{self.server.server_port}/upload/resumable/{sid}"
                self.send_response(200)
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            self._send_json(404, {"error": "not_found"})

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.startswith("/upload/resumable/"):
                sid = parsed.path[len("/upload/resumable/"):]
                with state.lock:
                    override = state.put_status_override
                if override == 302:
                    self._read_body()
                    self.send_response(302)
                    self.send_header("Location", "https://evil.example/redirect")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if override == 500:
                    self._read_body()
                    self._send_json(500, {"error": "internal_error"})
                    return
                data = self._read_body()
                if data is None:
                    # Aborted chunked upload stream — do NOT commit partial file.
                    return
                with state.lock:
                    sess = state.resumable_sessions.pop(sid, None)
                    if not sess:
                        self._send_json(404, {"error": "session_not_found"})
                        return
                    meta = sess["meta"]
                    fid = state.alloc_id("1RelayFil")
                    item = {
                        "id": fid,
                        "name": meta.get("name", "upload.bin"),
                        "mimeType": meta.get("mimeType") or sess["content_type"],
                        "size": str(len(data)),
                        "parents": meta.get("parents", []),
                        "trashed": False,
                        "appProperties": meta.get("appProperties", {}),
                        "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
                        "createdTime": "2026-12-25T14:05:00Z",
                        "modifiedTime": "2026-12-25T14:05:00Z",
                        "content": data,
                    }
                    state.files[fid] = item
                public = {k: v for k, v in item.items() if k != "content"}
                self._send_json(200, public)
                return
            self._send_json(404, {"error": "not_found"})

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/drive/v3/files":
                q = qs.get("q", [""])[0]
                with state.lock:
                    state.list_queries.append(q)
                    all_items = list(state.files.values())
                if "appProperties has { key='openhubbot_relay' and value='1' }" in q:
                    # Exclude pre-seeded FOLDER_TAGGED_RELAY so auto-create tests exercise creation.
                    items = [
                        f for f in all_items
                        if f.get("mimeType") == "application/vnd.google-apps.folder"
                        and not f.get("trashed")
                        and f.get("id") != FOLDER_TAGGED_RELAY
                        and (f.get("appProperties") or {}).get("openhubbot_relay") == "1"
                    ]
                else:
                    # Intentionally return ALL items (including outside/trashed/folder/shortcut)
                    # so we test the broker's server-side containment filter!
                    items = all_items
                payload = [{k: v for k, v in f.items() if k != "content"} for f in items]
                self._send_json(200, {"files": payload})
                return

            if parsed.path.startswith("/drive/v3/files/"):
                fid = parsed.path[len("/drive/v3/files/"):]
                with state.lock:
                    f = state.files.get(fid)
                if not f:
                    self._send_json(404, {"error": "not_found"})
                    return
                if qs.get("alt", [""])[0] == "media":
                    data = f.get("content", b"")
                    self.send_response(200)
                    self.send_header("Content-Type", f["mimeType"])
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._send_json(200, {k: v for k, v in f.items() if k != "content"})
                return

            self._send_json(404, {"error": "not_found"})

        def do_DELETE(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.startswith("/upload/resumable/"):
                sid = parsed.path[len("/upload/resumable/"):]
                with state.lock:
                    state.cancelled_sessions += 1
                    state.resumable_sessions.pop(sid, None)
                self.send_response(204)
                self.end_headers()
                return
            if parsed.path.startswith("/drive/v3/files/"):
                fid = parsed.path[len("/drive/v3/files/"):]
                with state.lock:
                    state.delete_calls.append(fid)
                    if fid not in state.files:
                        self._send_json(404, {"error": "not_found"})
                        return
                    del state.files[fid]
                self.send_response(204)
                self.end_headers()
                return
            self._send_json(404, {"error": "not_found"})

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def _run_bun(code: str) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".ts", delete=False, encoding="utf-8") as fh:
        fh.write(code)
        script_path = fh.name
    try:
        proc = subprocess.run(
            ["bun", script_path],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if proc.returncode != 0:
            raise AssertionError(f"bun failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout.strip().splitlines()[-1])
    finally:
        try:
            os.unlink(script_path)
        except OSError:
            pass


class GdriveRelayModuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = MockRelayGoogleState()
        self.server = _make_mock_relay_server(self.state)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.mock_origin = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_pure_helpers_and_clamp(self) -> None:
        code = f"""
import {{
  resolveRelayMaxBytes,
  hasGoogleOAuthScope,
  sanitizeRelayFileName,
  buildAttachmentContentDisposition,
  validateRelayTag,
  GDRIVE_RELAY_DEFAULT_MAX_BYTES,
  GDRIVE_RELAY_MIN_MAX_BYTES,
  GDRIVE_RELAY_MAX_MAX_BYTES,
  GDRIVE_DRIVE_FILE_SCOPE,
}} from {RELAY_TS};

console.log(JSON.stringify({{
  maxDefault: resolveRelayMaxBytes({{}}),
  maxInvalid: resolveRelayMaxBytes({{ GOOGLE_DRIVE_RELAY_MAX_BYTES: "nope" }}),
  maxLow: resolveRelayMaxBytes({{ GOOGLE_DRIVE_RELAY_MAX_BYTES: "100" }}),
  maxHigh: resolveRelayMaxBytes({{ GOOGLE_DRIVE_RELAY_MAX_BYTES: "999999999" }}),
  maxExact: resolveRelayMaxBytes({{ GOOGLE_DRIVE_RELAY_MAX_BYTES: "5242880" }}),
  wantDefault: GDRIVE_RELAY_DEFAULT_MAX_BYTES,
  wantMin: GDRIVE_RELAY_MIN_MAX_BYTES,
  wantMax: GDRIVE_RELAY_MAX_MAX_BYTES,
  scopeTrue: hasGoogleOAuthScope("openid https://www.googleapis.com/auth/drive.file email", GDRIVE_DRIVE_FILE_SCOPE),
  scopePrefixTrap: hasGoogleOAuthScope("openid https://www.googleapis.com/auth/drive.file.extra", GDRIVE_DRIVE_FILE_SCOPE),
  scopeFalse: hasGoogleOAuthScope("openid https://www.googleapis.com/auth/drive.readonly", GDRIVE_DRIVE_FILE_SCOPE),
  sanTraversal: sanitizeRelayFileName("../../etc/passwd"),
  sanWindows: sanitizeRelayFileName("C:\\\\Windows\\\\System32\\\\evil.exe"),
  sanCrlf: sanitizeRelayFileName("report\\r\\nX-Injected: 1.pdf"),
  sanDots: sanitizeRelayFileName(".."),
  sanEmpty: sanitizeRelayFileName("   "),
  sanKorean: sanitizeRelayFileName("한글 보고서 최종.pdf"),
  sanLongLen: sanitizeRelayFileName("가".repeat(250) + ".txt").length,
  cdKorean: buildAttachmentContentDisposition("한글 보고서 최종.pdf"),
  cdCrlf: buildAttachmentContentDisposition("a\\r\\nb.txt"),
  cdSpecial: buildAttachmentContentDisposition('bad"name\\\\test;1.txt'),
  tagOk: validateRelayTag("room_abc-123:main.v1"),
  tagInject: validateRelayTag("r1' or 1=1"),
  tagTooLong: validateRelayTag("a".repeat(120)),
}}));
"""
        res = _run_bun(code)
        self.assertEqual(res["maxDefault"], res["wantDefault"])
        self.assertEqual(res["maxInvalid"], res["wantDefault"])
        self.assertEqual(res["maxLow"], res["wantMin"])
        self.assertEqual(res["maxHigh"], res["wantMax"])
        self.assertEqual(res["maxExact"], 5 * 1024 * 1024)
        self.assertTrue(res["scopeTrue"])
        self.assertFalse(res["scopePrefixTrap"])
        self.assertFalse(res["scopeFalse"])
        self.assertEqual(res["sanTraversal"], "passwd")
        self.assertEqual(res["sanWindows"], "evil.exe")
        self.assertNotIn("\r", res["sanCrlf"])
        self.assertNotIn("\n", res["sanCrlf"])
        self.assertEqual(res["sanDots"], "upload.bin")
        self.assertEqual(res["sanEmpty"], "upload.bin")
        self.assertEqual(res["sanKorean"], "한글 보고서 최종.pdf")
        self.assertLessEqual(res["sanLongLen"], 180)
        self.assertIn("attachment; filename=", res["cdKorean"])
        self.assertIn("filename*=UTF-8''%ED%95%9C%EA%B8%80", res["cdKorean"])
        self.assertNotIn("\r", res["cdCrlf"])
        self.assertNotIn("\n", res["cdCrlf"])
        # Extract quoted filename="..." value and ensure no embedded quote, backslash, or semicolon.
        quoted_start = res["cdSpecial"].index('filename="') + len('filename="')
        quoted_end = res["cdSpecial"].index('"', quoted_start)
        quoted_val = res["cdSpecial"][quoted_start:quoted_end]
        self.assertNotIn('"', quoted_val)
        self.assertNotIn("\\", quoted_val)
        self.assertNotIn(";", quoted_val)
        self.assertEqual(res["tagOk"], "room_abc-123:main.v1")
        self.assertIsNone(res["tagInject"])
        self.assertIsNone(res["tagTooLong"])

    def test_relay_end_to_end_scopes_containment_pinning_and_migration(self) -> None:
        unique_marker = f"ZERO-HUB-STORAGE-MARKER-{secrets.token_hex(12)}"
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "peers.db"
            # Pre-create legacy PR 1 gdrive_connections table (missing relay_* columns)
            # to verify additive ALTER TABLE migration.
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE hub_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            conn.execute("""
                CREATE TABLE gdrive_connections (
                    hub_id TEXT PRIMARY KEY DEFAULT 'default',
                    connected_email TEXT,
                    scope TEXT NOT NULL DEFAULT '',
                    scope_mode TEXT NOT NULL DEFAULT 'unset',
                    allowed_folder_ids_json TEXT NOT NULL DEFAULT '[]',
                    vault_entry_name TEXT NOT NULL DEFAULT 'gdrive-refresh-token',
                    connected_at TEXT,
                    updated_at TEXT NOT NULL
                )
            """)
            conn.commit()
            conn.close()

            code = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};

const db = new Database({json.dumps(str(db_path))});
const env: Record<string, string | undefined> = {{
  CLAUDE_PEERS_HUB_TOKEN: {json.dumps(HUB_TOKEN)},
  CLAUDE_PEERS_VAULT_ADMIN_KEY: {json.dumps(VAULT_ADMIN)},
  CLAUDE_PEERS_VAULT_MASTER_KEY: {json.dumps(VAULT_MASTER)},
  GOOGLE_DRIVE_CLIENT_ID: {json.dumps(CLIENT_ID)},
  GOOGLE_DRIVE_CLIENT_SECRET: {json.dumps(CLIENT_SECRET)},
  GOOGLE_DRIVE_RELAY_MAX_BYTES: "1048576", // 1 MB (clamped min)
}};

const vault = createVaultModule({{ db, hubId: "default", env, dbDir: {json.dumps(tmpdir)} }});
const gdrive = createGdriveModule({{
  db, hubId: "default", vault, env,
  hubToken: {json.dumps(HUB_TOKEN)},
  isHubToken: (t) => t === {json.dumps(HUB_TOKEN)},
  isHubAuthenticated: (req) => req.headers.get("Authorization") === "Bearer " + {json.dumps(HUB_TOKEN)},
  isBotPeerTokenCaller: (req) => (req.headers.get("Authorization") || "").startsWith("Bearer ohb_pt_"),
  inferPublicOrigin: () => "http://127.0.0.1:7899",
  authUrl: {json.dumps(self.mock_origin + "/auth")},
  oauthOrigin: {json.dumps(self.mock_origin)},
  apiOrigin: {json.dumps(self.mock_origin)},
  allowInsecureTestOrigins: true,
}});

const cols = (db.query("PRAGMA table_info(gdrive_connections)").all() as Array<{{ name: string }}>).map((r) => r.name);

async function call(method: string, path: string, opts: any = {{}}) {{
  const headers = new Headers(opts.headers || {{}});
  if (opts.auth !== false && !headers.has("Authorization")) {{
    headers.set("Authorization", "Bearer " + {json.dumps(HUB_TOKEN)});
  }}
  let body: BodyInit | undefined = undefined;
  if (opts.rawBody !== undefined) {{
    body = opts.rawBody;
  }} else if (opts.jsonBody !== undefined) {{
    if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    body = JSON.stringify(opts.jsonBody);
  }}
  const url = new URL("http://127.0.0.1:7899" + path);
  const req = new Request(url.toString(), {{ method, headers, body }});
  const res = method === "GET" && url.pathname === "/api/integrations/gdrive/oauth/callback"
    ? await gdrive.handleOAuthCallback(req, url)
    : await gdrive.handleRoute(req, url, url.pathname, method);
  if (!res) throw new Error("Route returned null: " + method + " " + path);
  const bytes = new Uint8Array(await res.arrayBuffer());
  const text = new TextDecoder().decode(bytes);
  let json = null;
  try {{ json = JSON.parse(text); }} catch {{}}
  return {{
    status: res.status,
    text,
    bytesLen: bytes.length,
    json,
    headers: Object.fromEntries(res.headers.entries()),
  }};
}}

async function connect(enableRelay: boolean) {{
  const start = await call("POST", "/api/integrations/gdrive/oauth/start", enableRelay ? {{ jsonBody: {{ enable_relay: true }} }} : {{}});
  const state = new URL(start.json.auth_url).searchParams.get("state")!;
  const cb = await call("GET", `/api/integrations/gdrive/oauth/callback?code=c&state=${{encodeURIComponent(state)}}`, {{
    auth: false,
    headers: {{ Accept: "application/json" }},
  }});
  return {{ start, cb }};
}}

const out: Record<string, any> = {{ cols }};

// 1. Default readonly OAuth -> relay disabled
const ro = await connect(false);
out.roRequestedScope = ro.start.json.scope;
out.roStatus = (await call("GET", "/api/integrations/gdrive/status")).json;
out.roUpload = await call("POST", "/api/integrations/gdrive/relay/upload?name=a.txt", {{
  rawBody: "hi", headers: {{ "Content-Type": "text/plain", "Content-Length": "2" }},
}});
out.roList = await call("GET", "/api/integrations/gdrive/relay/files");
out.roDownload = await call("GET", "/api/integrations/gdrive/relay/files/{FILE_OUTSIDE}/download");
out.roDelete = await call("DELETE", "/api/integrations/gdrive/relay/files/{FILE_OUTSIDE}");
out.roPatchRelay = await call("PATCH", "/api/integrations/gdrive/config", {{
  jsonBody: {{ relay_folder_id: {json.dumps(FOLDER_CUSTOM_RELAY)} }},
}});

// Signal Python side via stdout? We run separate bun blocks per mock state mutation.
console.log(JSON.stringify(out));
"""
            # Set mock to readonly scope for phase 1.
            self.state.granted_scope = READONLY_SCOPE
            res1 = _run_bun(code)
            self.assertIn("relay_enabled", res1["cols"])
            self.assertIn("relay_folder_id", res1["cols"])
            self.assertIn("relay_folder_name", res1["cols"])
            self.assertEqual(res1["roRequestedScope"], READONLY_SCOPE)
            self.assertFalse(res1["roStatus"]["relay_enabled"])
            self.assertIsNone(res1["roStatus"]["relay_folder_id"])
            self.assertEqual(res1["roStatus"]["relay_max_bytes"], 1048576)
            for key in ("roUpload", "roList", "roDownload", "roDelete", "roPatchRelay"):
                self.assertEqual(res1[key]["status"], 403, f"{key}: {res1[key]}")
                self.assertEqual(res1[key]["json"]["error"], "relay_scope_not_enabled")

            # Phase 2: Partial consent (enable_relay=true requested, Google omits drive.file).
            self.state.granted_scope = READONLY_SCOPE
            code_partial = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};
const db = new Database({json.dumps(str(db_path))});
const env = {{
  CLAUDE_PEERS_HUB_TOKEN: {json.dumps(HUB_TOKEN)},
  CLAUDE_PEERS_VAULT_ADMIN_KEY: {json.dumps(VAULT_ADMIN)},
  CLAUDE_PEERS_VAULT_MASTER_KEY: {json.dumps(VAULT_MASTER)},
  GOOGLE_DRIVE_CLIENT_ID: {json.dumps(CLIENT_ID)},
  GOOGLE_DRIVE_CLIENT_SECRET: {json.dumps(CLIENT_SECRET)},
  GOOGLE_DRIVE_RELAY_MAX_BYTES: "1048576",
}};
const vault = createVaultModule({{ db, hubId: "default", env, dbDir: {json.dumps(tmpdir)} }});
const gdrive = createGdriveModule({{
  db, hubId: "default", vault, env,
  hubToken: {json.dumps(HUB_TOKEN)},
  isHubToken: (t) => t === {json.dumps(HUB_TOKEN)},
  isHubAuthenticated: (req) => req.headers.get("Authorization") === "Bearer " + {json.dumps(HUB_TOKEN)},
  isBotPeerTokenCaller: () => false,
  inferPublicOrigin: () => "http://127.0.0.1:7899",
  authUrl: {json.dumps(self.mock_origin + "/auth")},
  oauthOrigin: {json.dumps(self.mock_origin)},
  apiOrigin: {json.dumps(self.mock_origin)},
  allowInsecureTestOrigins: true,
}});
const s = await gdrive.handleRoute(
  new Request("http://127.0.0.1:7899/api/integrations/gdrive/oauth/start", {{
    method: "POST",
    headers: {{ Authorization: "Bearer " + {json.dumps(HUB_TOKEN)}, "Content-Type": "application/json" }},
    body: JSON.stringify({{ enable_relay: true }}),
  }}),
  new URL("http://127.0.0.1:7899/api/integrations/gdrive/oauth/start"),
  "/api/integrations/gdrive/oauth/start",
  "POST",
);
const sj = await s!.json() as any;
const state = new URL(sj.auth_url).searchParams.get("state")!;
const cbUrl = new URL(`http://127.0.0.1:7899/api/integrations/gdrive/oauth/callback?code=c&state=${{encodeURIComponent(state)}}`);
const cb = await gdrive.handleOAuthCallback(new Request(cbUrl.toString(), {{ headers: {{ Accept: "application/json" }} }}), cbUrl);
const cj = await cb.json() as any;
const st = await gdrive.handleRoute(
  new Request("http://127.0.0.1:7899/api/integrations/gdrive/status", {{ headers: {{ Authorization: "Bearer " + {json.dumps(HUB_TOKEN)} }} }}),
  new URL("http://127.0.0.1:7899/api/integrations/gdrive/status"),
  "/api/integrations/gdrive/status",
  "GET",
);
console.log(JSON.stringify({{ requested: sj.scope, cbRelay: cj.relay_enabled, status: await st!.json() }}));
"""
            res_partial = _run_bun(code_partial)
            self.assertIn("https://www.googleapis.com/auth/drive.file", res_partial["requested"])
            self.assertFalse(res_partial["cbRelay"])
            self.assertFalse(res_partial["status"]["relay_enabled"])

            # Phase 3: Google omits `scope` entirely -> fails closed!
            self.state.granted_scope = None
            res_omitted = _run_bun(code_partial)
            self.assertFalse(res_omitted["cbRelay"])
            self.assertFalse(res_omitted["status"]["relay_enabled"])

            # Phase 4: Full relay scope granted! Test upload, reuse, download, list, containment, oversize, delete.
            self.state.granted_scope = RELAY_SCOPE
            code_full = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};

const db = new Database({json.dumps(str(db_path))});
const env = {{
  CLAUDE_PEERS_HUB_TOKEN: {json.dumps(HUB_TOKEN)},
  CLAUDE_PEERS_VAULT_ADMIN_KEY: {json.dumps(VAULT_ADMIN)},
  CLAUDE_PEERS_VAULT_MASTER_KEY: {json.dumps(VAULT_MASTER)},
  GOOGLE_DRIVE_CLIENT_ID: {json.dumps(CLIENT_ID)},
  GOOGLE_DRIVE_CLIENT_SECRET: {json.dumps(CLIENT_SECRET)},
  GOOGLE_DRIVE_RELAY_MAX_BYTES: "1048576",
}};
const vault = createVaultModule({{ db, hubId: "default", env, dbDir: {json.dumps(tmpdir)} }});
const gdrive = createGdriveModule({{
  db, hubId: "default", vault, env,
  hubToken: {json.dumps(HUB_TOKEN)},
  isHubToken: (t) => t === {json.dumps(HUB_TOKEN)},
  isHubAuthenticated: (req) => req.headers.get("Authorization") === "Bearer " + {json.dumps(HUB_TOKEN)},
  isBotPeerTokenCaller: () => false,
  inferPublicOrigin: () => "http://127.0.0.1:7899",
  authUrl: {json.dumps(self.mock_origin + "/auth")},
  oauthOrigin: {json.dumps(self.mock_origin)},
  apiOrigin: {json.dumps(self.mock_origin)},
  allowInsecureTestOrigins: true,
}});

async function call(method: string, path: string, opts: any = {{}}) {{
  const headers = new Headers(opts.headers || {{}});
  if (opts.auth !== false && !headers.has("Authorization")) {{
    headers.set("Authorization", "Bearer " + {json.dumps(HUB_TOKEN)});
  }}
  let body: BodyInit | undefined = undefined;
  if (opts.rawBody !== undefined) body = opts.rawBody;
  else if (opts.jsonBody !== undefined) {{
    if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    body = JSON.stringify(opts.jsonBody);
  }}
  const url = new URL("http://127.0.0.1:7899" + path);
  const req = new Request(url.toString(), {{ method, headers, body }});
  const res = method === "GET" && url.pathname === "/api/integrations/gdrive/oauth/callback"
    ? await gdrive.handleOAuthCallback(req, url)
    : await gdrive.handleRoute(req, url, url.pathname, method);
  const text = await res!.text();
  let json = null;
  try {{ json = JSON.parse(text); }} catch {{}}
  return {{ status: res!.status, text, json, headers: Object.fromEntries(res!.headers.entries()) }};
}}

const s = await call("POST", "/api/integrations/gdrive/oauth/start", {{ jsonBody: {{ enable_relay: true }} }});
const state = new URL(s.json.auth_url).searchParams.get("state")!;
const cb = await call("GET", `/api/integrations/gdrive/oauth/callback?code=c&state=${{encodeURIComponent(state)}}`, {{
  auth: false, headers: {{ Accept: "application/json" }},
}});

const listBeforeUpload = await call("GET", "/api/integrations/gdrive/relay/files");

// Concurrent first uploads must create exactly ONE relay folder.
const [up1, up2] = await Promise.all([
  call(
    "POST",
    "/api/integrations/gdrive/relay/upload?name=" + encodeURIComponent("../../한글 보고서 최종.pdf") + "&room_id=room-alpha&task_id=task-42",
    {{
      rawBody: new TextEncoder().encode({json.dumps(unique_marker)}),
      headers: {{
        "Content-Type": "application/pdf",
        "Content-Length": String({len(unique_marker)}),
      }},
    }},
  ),
  call(
    "POST",
    "/api/integrations/gdrive/relay/upload?name=page.html&room_id=room-beta",
    {{
      rawBody: "<script>alert(1)</script>",
      headers: {{ "Content-Type": "text/html", "Content-Length": String("<script>alert(1)</script>".length) }},
    }},
  ),
]);

const svgBytes = "<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>";
const upSvg = await call(
  "POST",
  "/api/integrations/gdrive/relay/upload?name=icon.svg&room_id=room-beta",
  {{
    rawBody: svgBytes,
    headers: {{ "Content-Type": "image/svg+xml", "Content-Length": String(svgBytes.length) }},
  }},
);

const badRoom = await call("GET", "/api/integrations/gdrive/relay/files?room_id=" + encodeURIComponent("a' or 1=1"));
const badPageToken = await call("GET", "/api/integrations/gdrive/relay/files?page_token=" + "p".repeat(1025));
const bigStartBody = await call("POST", "/api/integrations/gdrive/oauth/start", {{
  rawBody: JSON.stringify({{ pad: "x".repeat(5000) }}),
  headers: {{ "Content-Type": "application/json", "Content-Length": "5020" }},
}});
const badRoomUpload = await call("POST", "/api/integrations/gdrive/relay/upload?name=x.txt&room_id=" + encodeURIComponent("a'b"), {{
  rawBody: "x", headers: {{ "Content-Type": "text/plain", "Content-Length": "1" }},
}});
const badMimeUpload = await call("POST", "/api/integrations/gdrive/relay/upload?name=x.txt", {{
  rawBody: "x", headers: {{ "Content-Type": "application/vnd.google-apps.folder", "Content-Length": "1" }},
}});

const missingLen = await call("POST", "/api/integrations/gdrive/relay/upload?name=nolen.bin", {{
  rawBody: "abc",
  headers: {{ "Content-Type": "application/octet-stream" }},
}});
const badLenNeg = await call("POST", "/api/integrations/gdrive/relay/upload?name=neg.bin", {{
  rawBody: "abc",
  headers: {{ "Content-Type": "application/octet-stream", "Content-Length": "-5" }},
}});
const badLenText = await call("POST", "/api/integrations/gdrive/relay/upload?name=txt.bin", {{
  rawBody: "abc",
  headers: {{ "Content-Type": "application/octet-stream", "Content-Length": "notanumber" }},
}});

const oversizeDeclared = await call("POST", "/api/integrations/gdrive/relay/upload?name=big.bin", {{
  rawBody: new Uint8Array(1048577),
  headers: {{ "Content-Type": "application/octet-stream", "Content-Length": "1048577" }},
}});

// Lying small Content-Length streaming > maxBytes -> must abort 413 AND cancel session!
const lyingStream = new ReadableStream({{
  start(controller) {{
    controller.enqueue(new Uint8Array(1048577));
    controller.close();
  }},
}});
const oversizeLying = await call("POST", "/api/integrations/gdrive/relay/upload?name=lying-big.bin", {{
  rawBody: lyingStream,
  headers: {{ "Content-Type": "application/octet-stream", "Content-Length": "10" }},
}});

// Lying small Content-Length below maxBytes (e.g., 600KB > 10) -> 400 content_length_mismatch AND cancel session!
const lyingSmallStream = new ReadableStream({{
  start(controller) {{
    controller.enqueue(new Uint8Array(600000));
    controller.close();
  }},
}});
const mismatchLying = await call("POST", "/api/integrations/gdrive/relay/upload?name=lying-mid.bin", {{
  rawBody: lyingSmallStream,
  headers: {{ "Content-Type": "application/octet-stream", "Content-Length": "10" }},
}});

const statusAfter = await call("GET", "/api/integrations/gdrive/status");
const listAll = await call("GET", "/api/integrations/gdrive/relay/files");
const listRoomA = await call("GET", "/api/integrations/gdrive/relay/files?room_id=room-alpha");

const dl1 = await call("GET", `/api/integrations/gdrive/relay/files/${{up1.json.relay_ref.file_id}}/download`);
const dl2 = await call("GET", `/api/integrations/gdrive/relay/files/${{up2.json.relay_ref.file_id}}/download`);
const dlSvg = await call("GET", `/api/integrations/gdrive/relay/files/${{upSvg.json.relay_ref.file_id}}/download`);

console.log(JSON.stringify({{
  cbRelay: cb.json.relay_enabled,
  listBeforeUpload: listBeforeUpload.json,
  up1Status: up1.status,
  up1Ref: up1.json.relay_ref,
  up2Status: up2.status,
  upSvgStatus: upSvg.status,
  badRoomStatus: badRoom.status,
  badPageTokenStatus: badPageToken.status,
  bigStartBodyStatus: bigStartBody.status,
  badRoomUploadStatus: badRoomUpload.status,
  badMimeUploadStatus: badMimeUpload.status,
  missingLen,
  badLenNegStatus: badLenNeg.status,
  badLenTextStatus: badLenText.status,
  oversizeDeclaredStatus: oversizeDeclared.status,
  oversizeLyingStatus: oversizeLying.status,
  mismatchLying,
  statusAfter: statusAfter.json,
  listAll: listAll.json,
  listRoomA: listRoomA.json,
  dl1Status: dl1.status,
  dl1Text: dl1.text,
  dl1Headers: dl1.headers,
  dl2ContentType: dl2.headers["content-type"],
  dl2Disposition: dl2.headers["content-disposition"],
  dl2Nosniff: dl2.headers["x-content-type-options"],
  dl2Cache: dl2.headers["cache-control"],
  dlSvgContentType: dlSvg.headers["content-type"],
}}));
"""
            res_full = _run_bun(code_full)
            self.assertTrue(res_full["cbRelay"])
            self.assertEqual(res_full["listBeforeUpload"]["files"], [])
            self.assertIsNone(res_full["listBeforeUpload"]["relay_folder_id"])
            self.assertEqual(self.state.folder_create_count, 1, "Concurrent uploads must auto-create only 1 relay folder")
            self.assertEqual(self.state.permission_calls, 0, "Must never create public/anyone permissions")

            self.assertEqual(res_full["up1Status"], 201)
            ref1 = res_full["up1Ref"]
            self.assertEqual(ref1["provider"], "gdrive-relay")
            self.assertEqual(ref1["name"], "한글 보고서 최종.pdf")
            self.assertEqual(ref1["room_id"], "room-alpha")
            self.assertEqual(ref1["task_id"], "task-42")
            self.assertEqual(res_full["up2Status"], 201)
            self.assertEqual(res_full["upSvgStatus"], 201)
            self.assertEqual(res_full["badRoomStatus"], 400)
            self.assertEqual(res_full["badPageTokenStatus"], 400)
            self.assertEqual(res_full["bigStartBodyStatus"], 413)
            self.assertEqual(res_full["badRoomUploadStatus"], 400)
            self.assertEqual(res_full["badMimeUploadStatus"], 400)
            self.assertEqual(res_full["missingLen"]["status"], 411)
            self.assertEqual(res_full["missingLen"]["json"]["error"], "length_required")
            self.assertEqual(res_full["badLenNegStatus"], 411)
            self.assertEqual(res_full["badLenTextStatus"], 411)
            self.assertEqual(res_full["oversizeDeclaredStatus"], 413)
            self.assertEqual(res_full["oversizeLyingStatus"], 413)
            self.assertEqual(res_full["mismatchLying"]["status"], 400)
            self.assertEqual(res_full["mismatchLying"]["json"]["error"], "content_length_mismatch")
            self.assertEqual(len(self.state.resumable_sessions), 0, "Aborted lying-length session must be cancelled")
            self.assertGreaterEqual(self.state.cancelled_sessions, 2)

            relay_folder_id = res_full["statusAfter"]["relay_folder_id"]
            self.assertTrue(res_full["statusAfter"]["relay_enabled"])
            self.assertEqual(res_full["statusAfter"]["relay_folder_name"], "openhubbot-relay")

            # Verify ZERO bytes of unique_marker exist in SQLite or anywhere in tmpdir!
            for p in Path(tmpdir).rglob("*"):
                if p.is_file():
                    self.assertNotIn(unique_marker.encode("utf-8"), p.read_bytes(), f"File bytes leaked to hub disk: {p}")

            # Verify list filtering & download security headers
            self.assertEqual(len(res_full["listAll"]["files"]), 3)
            self.assertEqual(len(res_full["listRoomA"]["files"]), 1)
            self.assertEqual(res_full["listRoomA"]["files"][0]["file_id"], ref1["file_id"])
            self.assertEqual(res_full["dl1Status"], 200)
            self.assertEqual(res_full["dl1Text"], unique_marker)
            self.assertIn("attachment; filename=", res_full["dl1Headers"]["content-disposition"])
            self.assertIn("filename*=UTF-8''%ED%95%9C%EA%B8%80", res_full["dl1Headers"]["content-disposition"])
            self.assertEqual(res_full["dl1Headers"]["x-content-type-options"], "nosniff")
            self.assertEqual(res_full["dl1Headers"]["cache-control"], "no-store")
            self.assertEqual(res_full["dl2ContentType"], "application/octet-stream")
            self.assertIn("attachment;", res_full["dl2Disposition"])
            self.assertEqual(res_full["dl2Nosniff"], "nosniff")
            self.assertEqual(res_full["dl2Cache"], "no-store")
            self.assertEqual(res_full["dlSvgContentType"], "application/octet-stream")

            # Phase 5: Inject trashed file, subfolder, and shortcut inside relay_folder_id,
            # then verify containment blocks ALL of them + outside file, and test evil Location,
            # custom relay_folder_id, delete, and re-auth dropping drive.file.
            with self.state.lock:
                self.state.files[FILE_TRASHED] = {
                    "id": FILE_TRASHED, "name": "gone.txt", "mimeType": "text/plain",
                    "parents": [relay_folder_id], "trashed": True, "appProperties": {}, "content": b"nope",
                }
                self.state.files[FOLDER_SUB_IN_RELAY] = {
                    "id": FOLDER_SUB_IN_RELAY, "name": "sub", "mimeType": "application/vnd.google-apps.folder",
                    "parents": [relay_folder_id], "trashed": False, "appProperties": {},
                }
                self.state.files[FILE_SHORTCUT_IN_RELAY] = {
                    "id": FILE_SHORTCUT_IN_RELAY, "name": "link", "mimeType": "application/vnd.google-apps.shortcut",
                    "parents": [relay_folder_id], "trashed": False, "appProperties": {},
                }
                self.state.evil_location = "https://evil.example/upload/steal"

            code_guard = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};

const db = new Database({json.dumps(str(db_path))});
const env = {{
  CLAUDE_PEERS_HUB_TOKEN: {json.dumps(HUB_TOKEN)},
  CLAUDE_PEERS_VAULT_ADMIN_KEY: {json.dumps(VAULT_ADMIN)},
  CLAUDE_PEERS_VAULT_MASTER_KEY: {json.dumps(VAULT_MASTER)},
  GOOGLE_DRIVE_CLIENT_ID: {json.dumps(CLIENT_ID)},
  GOOGLE_DRIVE_CLIENT_SECRET: {json.dumps(CLIENT_SECRET)},
}};
const vault = createVaultModule({{ db, hubId: "default", env, dbDir: {json.dumps(tmpdir)} }});
const gdrive = createGdriveModule({{
  db, hubId: "default", vault, env,
  hubToken: {json.dumps(HUB_TOKEN)},
  isHubToken: (t) => t === {json.dumps(HUB_TOKEN)},
  isHubAuthenticated: (req) => req.headers.get("Authorization") === "Bearer " + {json.dumps(HUB_TOKEN)},
  isBotPeerTokenCaller: () => false,
  inferPublicOrigin: () => "http://127.0.0.1:7899",
  authUrl: {json.dumps(self.mock_origin + "/auth")},
  oauthOrigin: {json.dumps(self.mock_origin)},
  apiOrigin: {json.dumps(self.mock_origin)},
  allowInsecureTestOrigins: true,
}});

async function call(method: string, path: string, opts: any = {{}}) {{
  const headers = new Headers(opts.headers || {{}});
  if (!headers.has("Authorization")) headers.set("Authorization", "Bearer " + {json.dumps(HUB_TOKEN)});
  let body: BodyInit | undefined = undefined;
  if (opts.rawBody !== undefined) body = opts.rawBody;
  else if (opts.jsonBody !== undefined) {{
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(opts.jsonBody);
  }}
  const url = new URL("http://127.0.0.1:7899" + path);
  const res = await gdrive.handleRoute(new Request(url.toString(), {{ method, headers, body }}), url, url.pathname, method);
  const text = await res!.text();
  let json = null;
  try {{ json = JSON.parse(text); }} catch {{}}
  return {{ status: res!.status, json }};
}}

const evilUpload = await call("POST", "/api/integrations/gdrive/relay/upload?name=x.txt", {{
  rawBody: "secret", headers: {{ "Content-Type": "text/plain", "Content-Length": "6" }},
}});
const listClean = await call("GET", "/api/integrations/gdrive/relay/files");
const blockedTargets = [
  {json.dumps(FILE_OUTSIDE)},
  {json.dumps(FILE_TRASHED)},
  {json.dumps(FOLDER_SUB_IN_RELAY)},
  {json.dumps(FILE_SHORTCUT_IN_RELAY)},
];
const dlBlocked = [];
const delBlocked = [];
for (const fid of blockedTargets) {{
  dlBlocked.push((await call("GET", `/api/integrations/gdrive/relay/files/${{fid}}/download`)).status);
  delBlocked.push((await call("DELETE", `/api/integrations/gdrive/relay/files/${{fid}}`)).status);
}}
const badId = (await call("GET", "/api/integrations/gdrive/relay/files/abc/download")).status;
const delOk = await call("DELETE", "/api/integrations/gdrive/relay/files/{ref1['file_id']}");
const dlAfterDel = (await call("GET", "/api/integrations/gdrive/relay/files/{ref1['file_id']}/download")).status;
const patchBadFolder = (await call("PATCH", "/api/integrations/gdrive/config", {{
  jsonBody: {{ relay_folder_id: {json.dumps(FILE_OUTSIDE)} }},
}})).status;
const patchUntaggedFolder = await call("PATCH", "/api/integrations/gdrive/config", {{
  jsonBody: {{ relay_folder_id: {json.dumps(FOLDER_CUSTOM_RELAY)} }},
}});
const patchTrashedTaggedFolder = (await call("PATCH", "/api/integrations/gdrive/config", {{
  jsonBody: {{ relay_folder_id: {json.dumps(FOLDER_TRASHED_TAGGED)} }},
}})).status;
const patchShortcutFolder = (await call("PATCH", "/api/integrations/gdrive/config", {{
  jsonBody: {{ relay_folder_id: {json.dumps(FILE_SHORTCUT_IN_RELAY)} }},
}})).status;
const patchGoodFolder = await call("PATCH", "/api/integrations/gdrive/config", {{
  jsonBody: {{ relay_folder_id: {json.dumps(FOLDER_TAGGED_RELAY)} }},
}});

console.log(JSON.stringify({{
  evilUpload,
  listCleanCount: listClean.json.files.length,
  dlBlocked,
  delBlocked,
  badId,
  delOk,
  dlAfterDel,
  patchBadFolder,
  patchUntaggedFolder,
  patchTrashedTaggedFolder,
  patchShortcutFolder,
  patchGoodFolderStatus: patchGoodFolder.status,
  patchGoodFolderId: patchGoodFolder.json.relay_folder_id,
  patchGoodFolderName: patchGoodFolder.json.relay_folder_name,
}}));
"""
            res_guard = _run_bun(code_guard)
            self.assertEqual(res_guard["evilUpload"]["status"], 502)
            self.assertEqual(res_guard["evilUpload"]["json"]["error"], "upstream_host_blocked")
            # Server-side list filter drops outside, trashed, subfolder, and shortcut items!
            self.assertEqual(res_guard["listCleanCount"], 3)
            self.assertEqual(res_guard["dlBlocked"], [403, 403, 403, 403])
            self.assertEqual(res_guard["delBlocked"], [403, 403, 403, 403])
            self.assertEqual(res_guard["badId"], 400)
            self.assertEqual(res_guard["delOk"]["status"], 200)
            self.assertTrue(res_guard["delOk"]["json"]["deleted"])
            self.assertEqual(res_guard["dlAfterDel"], 404)
            # Only the single valid file inside relay_folder_id ever triggered an upstream DELETE!
            self.assertEqual(self.state.delete_calls, [ref1["file_id"]])
            self.assertEqual(res_guard["patchBadFolder"], 400)
            self.assertEqual(res_guard["patchUntaggedFolder"]["status"], 403)
            self.assertEqual(res_guard["patchUntaggedFolder"]["json"]["error"], "relay_folder_not_tagged")
            self.assertEqual(res_guard["patchTrashedTaggedFolder"], 400)
            self.assertEqual(res_guard["patchShortcutFolder"], 400)
            self.assertEqual(res_guard["patchGoodFolderStatus"], 200)
            self.assertEqual(res_guard["patchGoodFolderId"], FOLDER_TAGGED_RELAY)
            self.assertEqual(res_guard["patchGoodFolderName"], "my-tagged-relay")

            # Phase 5b: Location with userinfo or #fragment rejected (502),
            # and PUT 500 / 302 both cancel the resumable upload session cleanly.
            for bad_loc in (
                f"http://user:pass@127.0.0.1:{self.server.server_port}/upload/resumable/u1",
                f"http://127.0.0.1:{self.server.server_port}/upload/resumable/u2#frag",
            ):
                with self.state.lock:
                    self.state.evil_location = bad_loc
                    self.state.put_status_override = None
                res_loc = _run_bun(code_guard.split("const listClean")[0] + "\nconsole.log(JSON.stringify({ evilUpload }));\n")
                self.assertEqual(res_loc["evilUpload"]["status"], 502, f"bad_loc={bad_loc}")
                self.assertEqual(res_loc["evilUpload"]["json"]["error"], "upstream_host_blocked")

            for override, want_status, want_err in (
                (500, 502, "relay_upload_failed"),
                (302, 502, "upstream_redirect_blocked"),
            ):
                with self.state.lock:
                    self.state.evil_location = None
                    self.state.put_status_override = override
                    before_cancel = self.state.cancelled_sessions
                res_put = _run_bun(code_guard.split("const listClean")[0] + "\nconsole.log(JSON.stringify({ evilUpload }));\n")
                self.assertEqual(res_put["evilUpload"]["status"], want_status)
                self.assertEqual(res_put["evilUpload"]["json"]["error"], want_err)
                self.assertEqual(len(self.state.resumable_sessions), 0)
                self.assertEqual(self.state.cancelled_sessions, before_cancel + 1)

            with self.state.lock:
                self.state.evil_location = None
                self.state.put_status_override = None

            # Phase 6a: Re-auth with a DIFFERENT email (even WITH drive.file) clears relay folder!
            with self.state.lock:
                self.state.account_email = "other@gmail.com"
                self.state.granted_scope = RELAY_SCOPE
            res_acct_change = _run_bun(code_partial)
            self.assertTrue(res_acct_change["cbRelay"])
            self.assertTrue(res_acct_change["status"]["relay_enabled"])
            self.assertIsNone(res_acct_change["status"]["relay_folder_id"])
            self.assertIsNone(res_acct_change["status"]["relay_folder_name"])

            # Phase 6b: Re-auth without drive.file drops relay_enabled -> false and clears folder.
            with self.state.lock:
                self.state.granted_scope = READONLY_SCOPE
            res_drop = _run_bun(code_partial)
            self.assertFalse(res_drop["cbRelay"])
            self.assertFalse(res_drop["status"]["relay_enabled"])
            self.assertIsNone(res_drop["status"]["relay_folder_id"])
            self.assertIsNone(res_drop["status"]["relay_folder_name"])

            # Phase 6c: DELETE /api/integrations/gdrive clears relay state completely.
            with self.state.lock:
                self.state.granted_scope = RELAY_SCOPE
            code_disc = code_partial.split("const st = await")[0] + f"""
await gdrive.handleRoute(
  new Request("http://127.0.0.1:7899/api/integrations/gdrive/config", {{
    method: "PATCH",
    headers: {{ Authorization: "Bearer " + {json.dumps(HUB_TOKEN)}, "Content-Type": "application/json" }},
    body: JSON.stringify({{ relay_folder_id: {json.dumps(FOLDER_TAGGED_RELAY)} }}),
  }}),
  new URL("http://127.0.0.1:7899/api/integrations/gdrive/config"),
  "/api/integrations/gdrive/config",
  "PATCH",
);
const delRes = await gdrive.handleRoute(
  new Request("http://127.0.0.1:7899/api/integrations/gdrive", {{
    method: "DELETE",
    headers: {{ Authorization: "Bearer " + {json.dumps(HUB_TOKEN)} }},
  }}),
  new URL("http://127.0.0.1:7899/api/integrations/gdrive"),
  "/api/integrations/gdrive",
  "DELETE",
);
const stAfter = await gdrive.handleRoute(
  new Request("http://127.0.0.1:7899/api/integrations/gdrive/status", {{
    headers: {{ Authorization: "Bearer " + {json.dumps(HUB_TOKEN)} }},
  }}),
  new URL("http://127.0.0.1:7899/api/integrations/gdrive/status"),
  "/api/integrations/gdrive/status",
  "GET",
);
console.log(JSON.stringify({{ del: await delRes!.json(), stAfter: await stAfter!.json() }}));
"""
            res_disc = _run_bun(code_disc)
            self.assertFalse(res_disc["del"]["relay_enabled"])
            self.assertIsNone(res_disc["del"]["relay_folder_id"])
            self.assertIsNone(res_disc["del"]["relay_folder_name"])
            self.assertFalse(res_disc["stAfter"]["relay_enabled"])
            self.assertIsNone(res_disc["stAfter"]["relay_folder_id"])
            self.assertIsNone(res_disc["stAfter"]["relay_folder_name"])


class GdriveRelayLiveBrokerTests(unittest.TestCase):
    """Live broker.remote-hub.ts gate checks for /api/integrations/gdrive/relay/*."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.port = _free_port()
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.log_path = Path(cls.tmpdir.name) / "broker.log"
        cls.log_file = open(cls.log_path, "w", encoding="utf-8")
        env = os.environ.copy()
        env.update({
            "CLAUDE_PEERS_PORT": str(cls.port),
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_DB": str(Path(cls.tmpdir.name) / "peers.db"),
            "CLAUDE_PEERS_HUB_TOKEN": HUB_TOKEN,
            "CLAUDE_PEERS_VAULT_ADMIN_KEY": VAULT_ADMIN,
            "CLAUDE_PEERS_VAULT_MASTER_KEY": VAULT_MASTER,
            "GOOGLE_DRIVE_CLIENT_ID": CLIENT_ID,
            "GOOGLE_DRIVE_CLIENT_SECRET": CLIENT_SECRET,
            "GOOGLE_DRIVE_RELAY_MAX_BYTES": "2097152",
            "HUBBOT_AUTO_START_RUST": "0",
        })
        cls.proc = subprocess.Popen(
            ["bun", "broker.remote-hub.ts"],
            cwd=REPO_ROOT,
            env=env,
            stdout=cls.log_file,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{cls.base_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("broker did not start in time:\n" + cls.log_path.read_text(encoding="utf-8", errors="ignore"))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.log_file.close()
        cls.tmpdir.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        token: str | None = HUB_TOKEN,
        body: dict | bytes | None = None,
        content_type: str | None = None,
    ) -> tuple[int, dict]:
        headers: dict[str, str] = {}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        data: bytes | None = None
        if isinstance(body, bytes):
            data = body
            if content_type:
                headers["Content-Type"] = content_type
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = content_type or "application/json"
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                return err.code, json.loads(raw)
            except Exception:
                return err.code, {"raw": raw}

    def test_auth_gates_and_binary_upload_content_type(self) -> None:
        # 1. Status surfaces relay metadata fields cleanly
        st, status = self._req("GET", "/api/integrations/gdrive/status")
        self.assertEqual(st, 200, status)
        self.assertFalse(status["relay_enabled"])
        self.assertIsNone(status["relay_folder_id"])
        self.assertIsNone(status["relay_folder_name"])
        self.assertEqual(status["relay_max_bytes"], 2097152)

        # 2. Unauthenticated rejected with 401
        for method, path, body, ctype in (
            ("POST", "/api/integrations/gdrive/relay/upload?name=a.bin", b"123", "application/octet-stream"),
            ("GET", "/api/integrations/gdrive/relay/files", None, None),
            ("GET", f"/api/integrations/gdrive/relay/files/{FILE_OUTSIDE}/download", None, None),
            ("DELETE", f"/api/integrations/gdrive/relay/files/{FILE_OUTSIDE}", None, None),
        ):
            st, _ = self._req(method, path, token=None, body=body, content_type=ctype)
            self.assertEqual(st, 401, f"expected 401 on {method} {path}, got {st}")

        # 3. Binary upload bypasses broker 415 gate (reaches handler -> 409 not connected)
        st, err = self._req(
            "POST",
            "/api/integrations/gdrive/relay/upload?name=a.bin",
            body=b"\x00\x01\x02\x03",
            content_type="application/octet-stream",
        )
        self.assertEqual(st, 409, err)
        self.assertEqual(err.get("error"), "gdrive_not_connected")

        # 4. Both bot and human peer tokens get 403 peer_token_forbidden on all relay routes
        for role in ("bot", "human"):
            st, reg = self._req("POST", "/register", body={
                "pid": 55500 if role == "bot" else 55501,
                "cwd": "/tmp",
                "git_root": None,
                "tty": None,
                "summary": f"relay-{role}",
                "logical_name": f"relay-{role}",
            })
            self.assertEqual(st, 200, reg)
            if role == "human":
                st, patched = self._req("PATCH", f"/api/peers/{reg['id']}", body={"role": "human"})
                self.assertEqual(st, 200, patched)
            st, tok = self._req("POST", f"/api/peers/{reg['id']}/tokens", body={"label": f"relay-{role}"})
            self.assertEqual(st, 201, tok)
            peer_tok = tok["token"]
            for method, path, body, ctype in (
                ("POST", "/api/integrations/gdrive/relay/upload?name=a.bin", b"123", "application/octet-stream"),
                ("GET", "/api/integrations/gdrive/relay/files", None, None),
                ("GET", f"/api/integrations/gdrive/relay/files/{FILE_OUTSIDE}/download", None, None),
                ("DELETE", f"/api/integrations/gdrive/relay/files/{FILE_OUTSIDE}", None, None),
            ):
                st, err = self._req(method, path, token=peer_tok, body=body, content_type=ctype)
                self.assertEqual(st, 403, f"{role} peer token must be forbidden on {method} {path}: {err}")
                self.assertEqual(err.get("error"), "peer_token_forbidden")


if __name__ == "__main__":
    unittest.main()
