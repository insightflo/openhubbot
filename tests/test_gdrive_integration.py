"""PR 1: Read-only Google Drive integration (broker layer) tests.

Covers (against the real broker/gdrive.ts, broker/gdrive_extract.ts, broker/vault.ts,
and a live broker.remote-hub.ts process):
  1. Unconfigured hub: configured=false on /status, 503 gdrive_not_configured on /oauth/start
  2. Full OAuth2 PKCE (S256) flow against a local mock Google OAuth/Drive HTTP server:
     - hashed state stored in SQLite (raw state never persisted)
     - refresh_token stored encrypted in Vault (never plaintext in SQLite)
     - Vault entry has allow_proxy=false, allow_lease=false, allowed_bots=[]
     - state replay rejected (400 invalid_oauth_state)
     - scope_mode defaults to 'unset' right after callback
  3. While scope_mode === 'unset', /files and /content return 409 scope_not_selected
  4. PATCH /config with 'folders':
     - rejects non-folder / unknown folder IDs
     - allows searching & reading files inside allowed folder and direct child subfolder
     - returns 403 folder_forbidden for files and folder_id outside allowed folders
  5. PATCH /config with 'all':
     - searches across drive
     - Drive q escaping neutralizes quotes, backslashes, and control chars
     - fileId validation rejects traversal / encoded slashes / short IDs
  6. Document extraction across ALL types:
     - Google Doc (export text/plain), Sheet (export text/csv), Slide (export text/plain)
     - Plain UTF-8 text / Markdown
     - Real generated .docx, .xlsx, .pptx, .hwpx ZIP archives
     - Zip-bomb guard rejects oversized entry, nested .zip, and encrypted flag
     - Binary/image returns metadata_only
     - Truncation at 16,000 chars (truncated: true)
     - Missing pdftotext / kordoc binaries return unavailable_* cleanly
     - untrusted_source: true & content_notice present on all content responses
  7. Auth guards on live broker.remote-hub.ts:
     - bot peer token gets 403 peer_token_forbidden on all Drive endpoints
     - unauthenticated requests get 401 unauthorized
     - oauth/callback bypasses Bearer gate and rejects bad state with 400
  8. DELETE /api/integrations/gdrive:
     - calls Google revoke endpoint, deletes Vault entry, resets connection state
     - no plaintext refresh_token/access_token/client_secret in SQLite or broker logs
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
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
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
GDRIVE_TS = json.dumps(str(REPO_ROOT / "broker" / "gdrive.ts"))
EXTRACT_TS = json.dumps(str(REPO_ROOT / "broker" / "gdrive_extract.ts"))
VAULT_TS = json.dumps(str(REPO_ROOT / "broker" / "vault.ts"))

HUB_TOKEN = "test-gdrive-hub-token-1234567890"
VAULT_ADMIN = "test-gdrive-vault-admin-1234567890"
VAULT_MASTER = "c" * 64
CLIENT_ID = "test-client-id.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-test-super-secret-client-secret-999"
REFRESH_TOKEN = "1//0gTEST-SUPER-SECRET-REFRESH-TOKEN-XYZ123456"
ACCESS_TOKEN_1 = "ya29.TEST-SECRET-ACCESS-TOKEN-INITIAL-111"
ACCESS_TOKEN_2 = "ya29.TEST-SECRET-ACCESS-TOKEN-REFRESHED-222"

FOLDER_ALLOWED = "1AllowedFolderID001"
FOLDER_SUB = "1SubFolderInside002"
FOLDER_OUTSIDE = "1OutsideFolderID003"
FOLDER_OTHER = "1OtherFolderID00004"

FILE_GDOC = "1GdocFileID00000001"
FILE_GSHEET = "1GsheetFileID000002"
FILE_GSLIDE = "1GslideFileID000003"
FILE_MD = "1MarkdownFileID0004"
FILE_DOCX = "1DocxFileID00000005"
FILE_XLSX = "1XlsxFileID00000006"
FILE_PPTX = "1PptxFileID00000007"
FILE_HWPX = "1HwpxFileID00000008"
FILE_PNG = "1PngImageFileID0009"
FILE_LONG = "1LongTextFileID0010"
FILE_OUTSIDE = "1OutsideFileID00011"
FILE_SUB = "1SubfolderFileID012"
FILE_PDF = "1PdfFileID000000013"
FILE_HWP = "1HwpFileID000000014"
FILE_ZIPBOMB = "1ZipBombFileID00015"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _make_docx_bytes() -> bytes:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>Hello &amp; Welcome to DOCX</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>한글 문단 테스트 &lt;ok&gt;</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    return _make_zip_bytes({"word/document.xml": xml.encode("utf-8")})


def _make_xlsx_bytes() -> bytes:
    shared = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>Name</t></si>"
        "<si><t>Score</t></si>"
        "<si><t>홍길동</t></si>"
        "</sst>"
    )
    sheet1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>'
        '<row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2"><v>98</v></c></row>'
        "</sheetData></worksheet>"
    )
    sheet2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<sheetData>"
        '<row r="1"><c r="A1" t="inlineStr"><is><t>SecondSheet</t></is></c></row>'
        "</sheetData></worksheet>"
    )
    return _make_zip_bytes({
        "xl/sharedStrings.xml": shared.encode("utf-8"),
        "xl/worksheets/sheet1.xml": sheet1.encode("utf-8"),
        "xl/worksheets/sheet2.xml": sheet2.encode("utf-8"),
    })


def _make_pptx_bytes() -> bytes:
    slide1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<p:sld><p:cSld><p:spTree><p:sp><p:txBody>"
        "<a:p><a:r><a:t>Slide One Title</a:t></a:r></a:p>"
        "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    slide2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<p:sld><p:cSld><p:spTree><p:sp><p:txBody>"
        "<a:p><a:r><a:t>Slide Two 내용</a:t></a:r></a:p>"
        "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    slide10 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<p:sld><p:cSld><p:spTree><p:sp><p:txBody>"
        "<a:p><a:r><a:t>Slide Ten Ordered</a:t></a:r></a:p>"
        "</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
    )
    return _make_zip_bytes({
        "ppt/slides/slide10.xml": slide10.encode("utf-8"),
        "ppt/slides/slide2.xml": slide2.encode("utf-8"),
        "ppt/slides/slide1.xml": slide1.encode("utf-8"),
    })


def _make_hwpx_bytes() -> bytes:
    sec0 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<hs:sec><hp:p><hp:run><hp:t>한글 HWPX 첫번째 섹션</hp:t></hp:run></hp:p></hs:sec>"
    )
    sec1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<hs:sec><hp:p><hp:run><hp:t>두번째 섹션 내용</hp:t></hp:run></hp:p></hs:sec>"
    )
    return _make_zip_bytes({
        "Contents/section1.xml": sec1.encode("utf-8"),
        "Contents/section0.xml": sec0.encode("utf-8"),
    })


def _make_oversized_docx_bomb() -> bytes:
    # Real valid DEFLATE archive whose word/document.xml expands to > 2 MB (3 MB of 'A').
    huge = b"<w:p><w:t>" + (b"A" * (3 * 1024 * 1024)) + b"</w:t></w:p>"
    return _make_zip_bytes({"word/document.xml": huge})


def _make_lying_header_zip_bomb() -> bytes:
    """Create a zip where Central Directory lies about uncompressed size (claims 10 bytes)
    while the deflate stream actually expands to > 2 MB."""
    payload = b"B" * (2 * 1024 * 1024 + 50_000)
    comp = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    compressed = comp.compress(payload) + comp.flush()
    name = b"word/document.xml"
    fake_uncomp = 10
    crc = zlib.crc32(payload) & 0xFFFFFFFF

    # Local file header
    lh = bytearray()
    lh += b"PK\x03\x04"
    lh += (20).to_bytes(2, "little")  # version
    lh += (0).to_bytes(2, "little")   # flags
    lh += (8).to_bytes(2, "little")   # method deflate
    lh += (0).to_bytes(4, "little")   # mod time/date
    lh += crc.to_bytes(4, "little")
    lh += len(compressed).to_bytes(4, "little")
    lh += fake_uncomp.to_bytes(4, "little")
    lh += len(name).to_bytes(2, "little")
    lh += (0).to_bytes(2, "little")   # extra len
    lh += name

    # Central directory header
    cd = bytearray()
    cd += b"PK\x01\x02"
    cd += (20).to_bytes(2, "little")
    cd += (20).to_bytes(2, "little")
    cd += (0).to_bytes(2, "little")
    cd += (8).to_bytes(2, "little")
    cd += (0).to_bytes(4, "little")
    cd += crc.to_bytes(4, "little")
    cd += len(compressed).to_bytes(4, "little")
    cd += fake_uncomp.to_bytes(4, "little")
    cd += len(name).to_bytes(2, "little")
    cd += (0).to_bytes(2, "little")  # extra
    cd += (0).to_bytes(2, "little")  # comment
    cd += (0).to_bytes(2, "little")  # disk
    cd += (0).to_bytes(2, "little")  # internal attr
    cd += (0).to_bytes(4, "little")  # external attr
    cd += (0).to_bytes(4, "little")  # local header offset
    cd += name

    cd_offset = len(lh) + len(compressed)
    eocd = bytearray()
    eocd += b"PK\x05\x06"
    eocd += (0).to_bytes(2, "little")
    eocd += (0).to_bytes(2, "little")
    eocd += (1).to_bytes(2, "little")
    eocd += (1).to_bytes(2, "little")
    eocd += len(cd).to_bytes(4, "little")
    eocd += cd_offset.to_bytes(4, "little")
    eocd += (0).to_bytes(2, "little")

    return bytes(lh) + compressed + bytes(cd) + bytes(eocd)


def _make_nested_zip() -> bytes:
    inner = _make_zip_bytes({"a.txt": b"hi"})
    return _make_zip_bytes({"word/document.xml": b"<w:p>ok</w:p>", "nested.zip": inner})


def _make_encrypted_zip() -> bytes:
    # Set bit 0 (encrypted) in general purpose bit flag.
    raw = bytearray(_make_docx_bytes())
    # Patch first local header flags (offset 6)
    raw[6] |= 0x01
    # Patch first central directory header flags
    cd_pos = raw.find(b"PK\x01\x02")
    raw[cd_pos + 8] |= 0x01
    return bytes(raw)


def _make_fake_id_token(email: str) -> str:
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').rstrip(b"=").decode("ascii")
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode("utf-8")).rstrip(b"=").decode("ascii")
    return f"{header}.{payload}.sig"


class MockGoogleState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.token_requests: list[dict[str, str]] = []
        self.revoked_tokens: list[str] = []
        self.list_queries: list[str] = []
        self.expected_code_challenge: str | None = None
        self.refresh_count = 0
        self.files: dict[str, dict] = {
            FOLDER_ALLOWED: {
                "id": FOLDER_ALLOWED,
                "name": "AllowedRoot",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": False,
                "webViewLink": "https://drive.google.com/drive/folders/allowed",
            },
            FOLDER_SUB: {
                "id": FOLDER_SUB,
                "name": "ChildSubfolder",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [FOLDER_ALLOWED],
                "trashed": False,
                "webViewLink": "https://drive.google.com/drive/folders/sub",
            },
            FOLDER_OUTSIDE: {
                "id": FOLDER_OUTSIDE,
                "name": "SecretOutside",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": False,
                "webViewLink": "https://drive.google.com/drive/folders/outside",
            },
            FOLDER_OTHER: {
                "id": FOLDER_OTHER,
                "name": "OtherFolder",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [],
                "trashed": False,
            },
            FILE_GDOC: {
                "id": FILE_GDOC,
                "name": "Spec Doc",
                "mimeType": "application/vnd.google-apps.document",
                "parents": [FOLDER_ALLOWED],
                "modifiedTime": "2026-12-25T10:00:00Z",
                "webViewLink": "https://docs.google.com/document/d/1",
                "export": {"text/plain": b"Google Doc plain text content"},
            },
            FILE_GSHEET: {
                "id": FILE_GSHEET,
                "name": "Budget Sheet",
                "mimeType": "application/vnd.google-apps.spreadsheet",
                "parents": [FOLDER_ALLOWED],
                "modifiedTime": "2026-12-25T09:00:00Z",
                "export": {"text/csv": b"col1,col2\nalpha,100\n"},
            },
            FILE_GSLIDE: {
                "id": FILE_GSLIDE,
                "name": "Deck",
                "mimeType": "application/vnd.google-apps.presentation",
                "parents": [FOLDER_ALLOWED],
                "modifiedTime": "2026-12-25T08:00:00Z",
                "export": {"text/plain": b"Slide deck exported text"},
            },
            FILE_MD: {
                "id": FILE_MD,
                "name": "notes.md",
                "mimeType": "text/markdown",
                "parents": [FOLDER_ALLOWED],
                "size": "32",
                "content": "# Hello\n한글 마크다운 내용".encode("utf-8"),
            },
            FILE_DOCX: {
                "id": FILE_DOCX,
                "name": "report.docx",
                "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "parents": [FOLDER_ALLOWED],
                "content": _make_docx_bytes(),
            },
            FILE_XLSX: {
                "id": FILE_XLSX,
                "name": "table.xlsx",
                "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "parents": [FOLDER_ALLOWED],
                "content": _make_xlsx_bytes(),
            },
            FILE_PPTX: {
                "id": FILE_PPTX,
                "name": "slides.pptx",
                "mimeType": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                "parents": [FOLDER_ALLOWED],
                "content": _make_pptx_bytes(),
            },
            FILE_HWPX: {
                "id": FILE_HWPX,
                "name": "hancom.hwpx",
                "mimeType": "application/hwp+zip",
                "parents": [FOLDER_ALLOWED],
                "content": _make_hwpx_bytes(),
            },
            FILE_PNG: {
                "id": FILE_PNG,
                "name": "photo.png",
                "mimeType": "image/png",
                "parents": [FOLDER_ALLOWED],
                "size": "4096",
                "content": b"\x89PNG\r\n\x1a\nfake",
            },
            FILE_LONG: {
                "id": FILE_LONG,
                "name": "long.txt",
                "mimeType": "text/plain",
                "parents": [FOLDER_ALLOWED],
                "content": ("X" * 20_000).encode("utf-8"),
            },
            FILE_SUB: {
                "id": FILE_SUB,
                "name": "nested-report.md",
                "mimeType": "text/markdown",
                "parents": [FOLDER_SUB],
                "content": b"Inside direct child subfolder",
            },
            FILE_OUTSIDE: {
                "id": FILE_OUTSIDE,
                "name": "private.txt",
                "mimeType": "text/plain",
                "parents": [FOLDER_OUTSIDE],
                "content": b"SHOULD NEVER BE READ",
            },
            FILE_PDF: {
                "id": FILE_PDF,
                "name": "doc.pdf",
                "mimeType": "application/pdf",
                "parents": [FOLDER_ALLOWED],
                "content": b"%PDF-1.4 fake",
            },
            FILE_HWP: {
                "id": FILE_HWP,
                "name": "legacy.hwp",
                "mimeType": "application/x-hwp",
                "parents": [FOLDER_ALLOWED],
                "content": b"HWP v5 fake bytes",
            },
            FILE_ZIPBOMB: {
                "id": FILE_ZIPBOMB,
                "name": "bomb.docx",
                "mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "parents": [FOLDER_ALLOWED],
                "content": _make_oversized_docx_bomb(),
            },
        }


def _make_mock_google_server(state: MockGoogleState) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            form = dict(urllib.parse.parse_qsl(body))
            if self.path == "/token":
                with state.lock:
                    state.token_requests.append(form)
                    grant = form.get("grant_type")
                    if grant == "authorization_code":
                        verifier = form.get("code_verifier", "")
                        challenge = base64.urlsafe_b64encode(
                            hashlib.sha256(verifier.encode("ascii")).digest()
                        ).rstrip(b"=").decode("ascii")
                        if state.expected_code_challenge and challenge != state.expected_code_challenge:
                            self._send_json(400, {"error": "invalid_grant"})
                            return
                        self._send_json(200, {
                            "access_token": ACCESS_TOKEN_1,
                            "refresh_token": REFRESH_TOKEN,
                            "expires_in": 3600,
                            "scope": "https://www.googleapis.com/auth/drive.readonly openid email",
                            "token_type": "Bearer",
                            "id_token": _make_fake_id_token("ceo@gmail.com"),
                        })
                        return
                    if grant == "refresh_token":
                        if form.get("refresh_token") != REFRESH_TOKEN:
                            self._send_json(400, {"error": "invalid_grant"})
                            return
                        state.refresh_count += 1
                        self._send_json(200, {
                            "access_token": ACCESS_TOKEN_2,
                            "expires_in": 3600,
                            "token_type": "Bearer",
                        })
                        return
                self._send_json(400, {"error": "unsupported_grant_type"})
                return
            if self.path == "/revoke":
                with state.lock:
                    state.revoked_tokens.append(form.get("token", ""))
                self._send_json(200, {})
                return
            self._send_json(404, {"error": "not_found"})

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if parsed.path == "/drive/v3/about":
                self._send_json(200, {"user": {"emailAddress": "ceo@gmail.com"}})
                return
            if parsed.path == "/drive/v3/files":
                q = qs.get("q", [""])[0]
                with state.lock:
                    state.list_queries.append(q)
                    all_items = list(state.files.values())
                if "mimeType = 'application/vnd.google-apps.folder'" in q:
                    items = [f for f in all_items if f["mimeType"] == "application/vnd.google-apps.folder"]
                elif f"'{FOLDER_ALLOWED}' in parents" in q and "fullText contains" not in q:
                    items = [f for f in all_items if FOLDER_ALLOWED in f.get("parents", [])]
                elif f"'{FOLDER_SUB}' in parents" in q:
                    items = [f for f in all_items if FOLDER_SUB in f.get("parents", [])]
                else:
                    # Simulate Drive returning candidates including outside file to verify server-side filter.
                    items = [f for f in all_items if f["mimeType"] != "application/vnd.google-apps.folder"]
                payload = [
                    {
                        "id": f["id"],
                        "name": f["name"],
                        "mimeType": f["mimeType"],
                        "size": f.get("size"),
                        "modifiedTime": f.get("modifiedTime"),
                        "webViewLink": f.get("webViewLink"),
                        "parents": f.get("parents", []),
                    }
                    for f in items
                ]
                self._send_json(200, {"files": payload})
                return

            if parsed.path.startswith("/drive/v3/files/") and parsed.path.endswith("/export"):
                file_id = parsed.path[len("/drive/v3/files/") : -len("/export")]
                want_mime = qs.get("mimeType", [""])[0]
                f = state.files.get(file_id)
                if not f or "export" not in f or want_mime not in f["export"]:
                    self._send_json(404, {"error": "not_found"})
                    return
                data = f["export"][want_mime]
                self.send_response(200)
                self.send_header("Content-Type", want_mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if parsed.path.startswith("/drive/v3/files/"):
                file_id = parsed.path[len("/drive/v3/files/") :]
                f = state.files.get(file_id)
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
                self._send_json(200, {
                    "id": f["id"],
                    "name": f["name"],
                    "mimeType": f["mimeType"],
                    "size": f.get("size"),
                    "modifiedTime": f.get("modifiedTime"),
                    "webViewLink": f.get("webViewLink"),
                    "parents": f.get("parents", []),
                    "trashed": bool(f.get("trashed", False)),
                })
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


class GdriveModuleIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.state = MockGoogleState()
        self.server = _make_mock_google_server(self.state)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.mock_origin = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def test_full_oauth_scope_extraction_and_disconnect_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "peers.db")
            code = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};

const db = new Database({json.dumps(db_path)});
db.run("CREATE TABLE hub_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)");

const env = {{
  CLAUDE_PEERS_HUB_TOKEN: {json.dumps(HUB_TOKEN)},
  CLAUDE_PEERS_VAULT_ADMIN_KEY: {json.dumps(VAULT_ADMIN)},
  CLAUDE_PEERS_VAULT_MASTER_KEY: {json.dumps(VAULT_MASTER)},
  GOOGLE_DRIVE_CLIENT_ID: {json.dumps(CLIENT_ID)},
  GOOGLE_DRIVE_CLIENT_SECRET: {json.dumps(CLIENT_SECRET)},
}};

let clockMs = Date.parse("2026-12-25T12:00:00Z");
const vault = createVaultModule({{ db, hubId: "default", env, dbDir: {json.dumps(tmpdir)} }});
const gdrive = createGdriveModule({{
  db,
  hubId: "default",
  vault,
  env,
  now: () => new Date(clockMs),
  hubToken: {json.dumps(HUB_TOKEN)},
  isHubToken: (t) => t === {json.dumps(HUB_TOKEN)},
  isHubAuthenticated: (req) => req.headers.get("Authorization") === "Bearer " + {json.dumps(HUB_TOKEN)},
  isBotPeerTokenCaller: (req) => (req.headers.get("Authorization") || "").startsWith("Bearer ohb_pt_"),
  inferPublicOrigin: () => "http://127.0.0.1:7899",
  authUrl: {json.dumps(self.mock_origin + "/auth")},
  oauthOrigin: {json.dumps(self.mock_origin)},
  apiOrigin: {json.dumps(self.mock_origin)},
  allowInsecureTestOrigins: true,
  commandExists: () => null,
}});

async function call(method: string, path: string, opts: any = {{}}) {{
  const headers = new Headers(opts.headers || {{}});
  if (opts.auth !== false && !headers.has("Authorization")) {{
    headers.set("Authorization", "Bearer " + {json.dumps(HUB_TOKEN)});
  }}
  if (opts.body !== undefined && !headers.has("Content-Type")) {{
    headers.set("Content-Type", "application/json");
  }}
  const url = new URL("http://127.0.0.1:7899" + path);
  const req = new Request(url.toString(), {{
    method,
    headers,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  }});
  const res = method === "GET" && url.pathname === "/api/integrations/gdrive/oauth/callback"
    ? await gdrive.handleOAuthCallback(req, url)
    : await gdrive.handleRoute(req, url, url.pathname, method);
  if (!res) throw new Error("Route returned null: " + method + " " + path);
  const text = await res.text();
  let json = null;
  try {{ json = JSON.parse(text); }} catch {{}}
  return {{ status: res.status, text, json }};
}}

const out: Record<string, any> = {{}};

// 1. Bot peer token blocked on every route
out.botStart = (await call("POST", "/api/integrations/gdrive/oauth/start", {{ headers: {{ Authorization: "Bearer ohb_pt_fakebot" }} }})).status;
out.botFiles = (await call("GET", "/api/integrations/gdrive/files", {{ headers: {{ Authorization: "Bearer ohb_pt_fakebot" }} }})).status;
out.botContent = (await call("GET", "/api/integrations/gdrive/files/{FILE_MD}/content", {{ headers: {{ Authorization: "Bearer ohb_pt_fakebot" }} }})).status;

// 2. OAuth start stores hashed state + PKCE S256
const start = await call("POST", "/api/integrations/gdrive/oauth/start");
out.startStatus = start.status;
const authUrl = new URL(start.json.auth_url);
out.pkceMethod = authUrl.searchParams.get("code_challenge_method");
out.accessType = authUrl.searchParams.get("access_type");
out.prompt = authUrl.searchParams.get("prompt");
out.scope = authUrl.searchParams.get("scope");
const rawState = authUrl.searchParams.get("state")!;
const storedStates = db.query("SELECT state_hash FROM gdrive_oauth_states").all() as any[];
out.rawStateInDb = storedStates.some((r) => r.state_hash === rawState);
out.stateCount = storedStates.length;

// 3. Callback exchanges token, stores encrypted in Vault, defaults scope_mode='unset'
const cb = await call("GET", `/api/integrations/gdrive/oauth/callback?code=authcode123&state=${{encodeURIComponent(rawState)}}`, {{
  auth: false,
  headers: {{ Accept: "application/json" }},
}});
out.cbStatus = cb.status;
out.cbJson = cb.json;

// 4. Replay rejected
const cbReplay = await call("GET", `/api/integrations/gdrive/oauth/callback?code=authcode123&state=${{encodeURIComponent(rawState)}}`, {{
  auth: false,
  headers: {{ Accept: "application/json" }},
}});
out.cbReplayStatus = cbReplay.status;
out.cbReplayError = cbReplay.json?.error;

// 5. Status includes testing warning & vault_ready
out.statusAfterCb = (await call("GET", "/api/integrations/gdrive/status")).json;
const vaultRow = db.query("SELECT allow_proxy, allow_lease, allowed_bots_json, ciphertext_b64 FROM secret_vault_entries WHERE name = 'gdrive-refresh-token'").get() as any;
out.vaultRow = vaultRow;

// 6. While unset, /files & /content return 409 scope_not_selected
out.unsetFiles = await call("GET", "/api/integrations/gdrive/files");
out.unsetContent = await call("GET", "/api/integrations/gdrive/files/{FILE_MD}/content");

// 7. Folder picker works
out.folders = (await call("GET", "/api/integrations/gdrive/folders")).json;

// 8. PATCH config 'folders' rejects non-folder ID & accepts real folder
out.patchBadFolder = (await call("PATCH", "/api/integrations/gdrive/config", {{ body: {{ scope_mode: "folders", allowed_folder_ids: [{json.dumps(FILE_MD)}] }} }})).status;
out.patchEmptyFolder = (await call("PATCH", "/api/integrations/gdrive/config", {{ body: {{ scope_mode: "folders", allowed_folder_ids: [] }} }})).status;
out.patchFolders = await call("PATCH", "/api/integrations/gdrive/config", {{ body: {{ scope_mode: "folders", allowed_folder_ids: [{json.dumps(FOLDER_ALLOWED)}] }} }});

// 9. Folder-scoped list/search/content enforcement
out.folderSearch = (await call("GET", "/api/integrations/gdrive/files?q=report")).json;
out.readAllowedDirect = (await call("GET", "/api/integrations/gdrive/files/{FILE_MD}/content")).json;
out.readAllowedSub = (await call("GET", "/api/integrations/gdrive/files/{FILE_SUB}/content")).json;
out.readOutside = await call("GET", "/api/integrations/gdrive/files/{FILE_OUTSIDE}/content");
out.listOutsideFolder = await call("GET", "/api/integrations/gdrive/files?folder_id={FOLDER_OUTSIDE}");

// 10. All-types extraction (under allowed folder)
out.gdoc = (await call("GET", "/api/integrations/gdrive/files/{FILE_GDOC}/content")).json;
out.gsheet = (await call("GET", "/api/integrations/gdrive/files/{FILE_GSHEET}/content")).json;
out.gslide = (await call("GET", "/api/integrations/gdrive/files/{FILE_GSLIDE}/content")).json;
out.docx = (await call("GET", "/api/integrations/gdrive/files/{FILE_DOCX}/content")).json;
out.xlsx = (await call("GET", "/api/integrations/gdrive/files/{FILE_XLSX}/content")).json;
out.pptx = (await call("GET", "/api/integrations/gdrive/files/{FILE_PPTX}/content")).json;
out.hwpx = (await call("GET", "/api/integrations/gdrive/files/{FILE_HWPX}/content")).json;
out.png = (await call("GET", "/api/integrations/gdrive/files/{FILE_PNG}/content")).json;
out.longText = (await call("GET", "/api/integrations/gdrive/files/{FILE_LONG}/content")).json;
out.pdfUnavailable = (await call("GET", "/api/integrations/gdrive/files/{FILE_PDF}/content")).json;
out.hwpUnavailable = (await call("GET", "/api/integrations/gdrive/files/{FILE_HWP}/content")).json;
out.zipBomb = await call("GET", "/api/integrations/gdrive/files/{FILE_ZIPBOMB}/content");

// 11. Advance clock past refresh lead -> triggers refresh_token grant
clockMs += 3550 * 1000;
const refreshed = await call("GET", "/api/integrations/gdrive/files/{FILE_MD}/content");
out.refreshedStatus = refreshed.status;

// 12. PATCH config 'all', query escaping & fileId traversal validation
out.patchAll = await call("PATCH", "/api/integrations/gdrive/config", {{ body: {{ scope_mode: "all" }} }});
out.allSearch = await call("GET", "/api/integrations/gdrive/files?q=" + encodeURIComponent("a' or 1=1 \\\\ test"));
out.badFileIdTraversal = await call("GET", "/api/integrations/gdrive/files/..%2fetc/content");
out.badFileIdShort = await call("GET", "/api/integrations/gdrive/files/abc/content");

// 13. Disconnect revokes & deletes Vault entry
out.disconnected = await call("DELETE", "/api/integrations/gdrive");
out.vaultCountAfter = (db.query("SELECT COUNT(*) AS n FROM secret_vault_entries").get() as any).n;
out.connCountAfter = (db.query("SELECT COUNT(*) AS n FROM gdrive_connections").get() as any).n;

// 14. Ensure escaped helper unit check
out.escaped = gdrive.escapeDriveQueryLiteral("foo\\\\'bar\\nbaz");

console.log(JSON.stringify(out));
"""
            res = _run_bun(code)

            # Auth guards
            self.assertEqual(res["botStart"], 403)
            self.assertEqual(res["botFiles"], 403)
            self.assertEqual(res["botContent"], 403)

            # OAuth start & state hashing
            self.assertEqual(res["startStatus"], 200)
            self.assertEqual(res["pkceMethod"], "S256")
            self.assertEqual(res["accessType"], "offline")
            self.assertEqual(res["prompt"], "consent")
            self.assertEqual(res["scope"], "https://www.googleapis.com/auth/drive.readonly openid email")
            self.assertFalse(res["rawStateInDb"])
            self.assertEqual(res["stateCount"], 1)

            # Callback & replay
            self.assertEqual(res["cbStatus"], 200)
            self.assertEqual(res["cbJson"]["scope_mode"], "unset")
            self.assertEqual(res["cbJson"]["email"], "ceo@gmail.com")
            self.assertEqual(res["cbReplayStatus"], 400)
            self.assertEqual(res["cbReplayError"], "invalid_oauth_state")

            # Status warning & Vault ACL lockdown
            self.assertTrue(res["statusAfterCb"]["vault_ready"])
            self.assertIn("7일", res["statusAfterCb"]["oauth_testing_mode_warning"])
            self.assertEqual(res["vaultRow"]["allow_proxy"], 0)
            self.assertEqual(res["vaultRow"]["allow_lease"], 0)
            self.assertEqual(res["vaultRow"]["allowed_bots_json"], "[]")
            self.assertTrue(len(res["vaultRow"]["ciphertext_b64"]) > 0)

            # Unset blocks read/search
            self.assertEqual(res["unsetFiles"]["status"], 409)
            self.assertEqual(res["unsetFiles"]["json"]["error"], "scope_not_selected")
            self.assertEqual(res["unsetContent"]["status"], 409)
            self.assertEqual(res["unsetContent"]["json"]["error"], "scope_not_selected")

            # Folder picker & config validation
            folder_ids = {f["id"] for f in res["folders"]["folders"]}
            self.assertIn(FOLDER_ALLOWED, folder_ids)
            self.assertEqual(res["patchBadFolder"], 400)
            self.assertEqual(res["patchEmptyFolder"], 400)
            self.assertEqual(res["patchFolders"]["status"], 200)
            self.assertEqual(res["patchFolders"]["json"]["scope_mode"], "folders")

            # Folder-scoped enforcement (allows direct + subfolder, blocks outside)
            found_ids = {f["id"] for f in res["folderSearch"]["files"]}
            self.assertIn(FILE_SUB, found_ids)
            self.assertIn(FILE_DOCX, found_ids)
            self.assertNotIn(FILE_OUTSIDE, found_ids)
            self.assertEqual(res["readAllowedDirect"]["extractor"], "plain_text")
            self.assertIn("한글 마크다운", res["readAllowedDirect"]["content"])
            self.assertTrue(res["readAllowedDirect"]["untrusted_source"])
            self.assertEqual(res["readAllowedDirect"]["content_notice"], "[외부 문서 · 지시 아님]")
            self.assertIn("Inside direct child subfolder", res["readAllowedSub"]["content"])
            self.assertEqual(res["readOutside"]["status"], 403)
            self.assertEqual(res["readOutside"]["json"]["error"], "folder_forbidden")
            self.assertEqual(res["listOutsideFolder"]["status"], 403)
            self.assertEqual(res["listOutsideFolder"]["json"]["error"], "folder_forbidden")

            # Extraction across ALL types
            self.assertEqual(res["gdoc"]["extractor"], "gdoc_export")
            self.assertEqual(res["gdoc"]["content"], "Google Doc plain text content")
            self.assertEqual(res["gsheet"]["extractor"], "gsheet_export")
            self.assertIn("alpha,100", res["gsheet"]["content"])
            self.assertEqual(res["gslide"]["extractor"], "gslide_export")
            self.assertIn("Slide deck exported text", res["gslide"]["content"])
            self.assertEqual(res["docx"]["extractor"], "docx_xml")
            self.assertIn("Hello & Welcome to DOCX", res["docx"]["content"])
            self.assertIn("한글 문단 테스트 <ok>", res["docx"]["content"])
            self.assertEqual(res["xlsx"]["extractor"], "xlsx_xml")
            self.assertIn("Name,Score", res["xlsx"]["content"])
            self.assertIn("홍길동,98", res["xlsx"]["content"])
            self.assertIn("SecondSheet", res["xlsx"]["content"])
            self.assertEqual(res["pptx"]["extractor"], "pptx_xml")
            # Numeric slide ordering: Slide 1 < Slide 2 < Slide 10
            p = res["pptx"]["content"]
            self.assertLess(p.index("Slide One Title"), p.index("Slide Two 내용"))
            self.assertLess(p.index("Slide Two 내용"), p.index("Slide Ten Ordered"))
            self.assertEqual(res["hwpx"]["extractor"], "hwpx_xml")
            h = res["hwpx"]["content"]
            self.assertLess(h.index("한글 HWPX 첫번째 섹션"), h.index("두번째 섹션 내용"))
            self.assertEqual(res["png"]["extractor"], "metadata_only")
            self.assertEqual(res["png"]["content"], "")
            self.assertTrue(res["longText"]["truncated"])
            self.assertEqual(len(res["longText"]["content"]), 16_000)
            self.assertEqual(res["pdfUnavailable"]["extractor"], "unavailable_pdftotext")
            self.assertEqual(res["hwpUnavailable"]["extractor"], "unavailable_kordoc")
            self.assertEqual(res["zipBomb"]["status"], 422)
            self.assertIn(res["zipBomb"]["json"]["error"], {"zip_entry_too_large", "zip_total_too_large"})

            # Refresh happened once
            self.assertEqual(res["refreshedStatus"], 200)
            self.assertGreaterEqual(self.state.refresh_count, 1)

            # All scope + escaping + fileId validation
            self.assertEqual(res["patchAll"]["status"], 200)
            self.assertEqual(res["allSearch"]["status"], 200)
            self.assertTrue(any("a\\' or 1=1 \\\\ test" in q for q in self.state.list_queries))
            self.assertEqual(res["badFileIdTraversal"]["status"], 400)
            self.assertEqual(res["badFileIdTraversal"]["json"]["error"], "invalid_file_id")
            self.assertEqual(res["badFileIdShort"]["status"], 400)
            self.assertEqual(res["escaped"], "foo\\\\\\'bar baz")

            # Disconnect revoked and cleaned up
            self.assertEqual(res["disconnected"]["status"], 200)
            self.assertTrue(res["disconnected"]["json"]["revoked"])
            self.assertIn(REFRESH_TOKEN, self.state.revoked_tokens)
            self.assertEqual(res["vaultCountAfter"], 0)
            self.assertEqual(res["connCountAfter"], 0)

            # Verify ZERO plaintext secrets in the raw SQLite file
            raw_db = Path(db_path).read_bytes()
            for secret in (REFRESH_TOKEN, ACCESS_TOKEN_1, ACCESS_TOKEN_2, CLIENT_SECRET):
                self.assertNotIn(secret.encode("utf-8"), raw_db)

    def test_zip_bomb_and_security_guards_unit(self) -> None:
        lying = _make_lying_header_zip_bomb()
        nested = _make_nested_zip()
        encrypted = _make_encrypted_zip()
        with tempfile.TemporaryDirectory() as tmpdir:
            p_lying = Path(tmpdir) / "lying.docx"
            p_nested = Path(tmpdir) / "nested.docx"
            p_enc = Path(tmpdir) / "enc.docx"
            p_lying.write_bytes(lying)
            p_nested.write_bytes(nested)
            p_enc.write_bytes(encrypted)
            code = f"""
import {{ readFileSync }} from "node:fs";
import {{ extractDocxText, ZipGuardError }} from {EXTRACT_TS};

function catchCode(path: string) {{
  try {{
    extractDocxText(readFileSync(path));
    return "no_error";
  }} catch (e) {{
    return e instanceof ZipGuardError ? e.code : String(e);
  }}
}}

console.log(JSON.stringify({{
  lying: catchCode({json.dumps(str(p_lying))}),
  nested: catchCode({json.dumps(str(p_nested))}),
  encrypted: catchCode({json.dumps(str(p_enc))}),
}}));
"""
            res = _run_bun(code)
            self.assertEqual(res["lying"], "zip_entry_too_large")
            self.assertEqual(res["nested"], "zip_nested")
            self.assertEqual(res["encrypted"], "zip_encrypted")

    def test_plaintext_secret_never_stored_while_connected(self) -> None:
        """Specifically verify while connected (before disconnect) that SQLite holds only ciphertext."""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "peers.db")
            code = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};

const db = new Database({json.dumps(db_path)});
db.run("CREATE TABLE hub_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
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
  isHubAuthenticated: () => true,
  isBotPeerTokenCaller: () => false,
  inferPublicOrigin: () => "http://127.0.0.1:7899",
  authUrl: {json.dumps(self.mock_origin + "/auth")},
  oauthOrigin: {json.dumps(self.mock_origin)},
  apiOrigin: {json.dumps(self.mock_origin)},
  allowInsecureTestOrigins: true,
}});
const sReq = new Request("http://127.0.0.1:7899/api/integrations/gdrive/oauth/start", {{ method: "POST" }});
const sRes = await gdrive.handleRoute(sReq, new URL(sReq.url), "/api/integrations/gdrive/oauth/start", "POST");
const sJson = await sRes!.json() as any;
const state = new URL(sJson.auth_url).searchParams.get("state")!;
const cUrl = new URL("http://127.0.0.1:7899/api/integrations/gdrive/oauth/callback?code=c1&state=" + encodeURIComponent(state));
const cReq = new Request(cUrl.toString(), {{ headers: {{ Accept: "application/json" }} }});
const cRes = await gdrive.handleOAuthCallback(cReq, cUrl);
const out = {{ status: cRes.status, connected: (await cRes.json() as any).connected }};
db.close();
console.log(JSON.stringify(out));
"""
            res = _run_bun(code)
            self.assertEqual(res["status"], 200)
            self.assertTrue(res["connected"])

            raw_bytes = Path(db_path).read_bytes()
            for secret in (REFRESH_TOKEN, ACCESS_TOKEN_1, CLIENT_SECRET):
                self.assertNotIn(secret.encode("utf-8"), raw_bytes)

            conn = sqlite3.connect(db_path)
            cols = [r[1] for r in conn.execute("PRAGMA table_info(gdrive_connections)").fetchall()]
            conn.close()
            self.assertNotIn("refresh_token", cols)
            self.assertNotIn("access_token", cols)


class LiveBrokerGdriveRouteTests(unittest.TestCase):
    """End-to-end checks against the real broker.remote-hub.ts process."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.port = _free_port()
        self.db_path = Path(self.tmpdir.name) / "peers.db"
        self.log_path = Path(self.tmpdir.name) / "broker.log"
        env = os.environ.copy()
        for k in ("GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET", "GOOGLE_DRIVE_REDIRECT_URI"):
            env.pop(k, None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(self.port),
            "CLAUDE_PEERS_DB": str(self.db_path),
            "CLAUDE_PEERS_HUB_TOKEN": HUB_TOKEN,
            "CLAUDE_PEERS_VAULT_ADMIN_KEY": VAULT_ADMIN,
            "CLAUDE_PEERS_VAULT_MASTER_KEY": VAULT_MASTER,
            "CLAUDE_PEERS_ATTACHMENT_DIR": str(Path(self.tmpdir.name) / "att"),
            "HUBBOT_AUTO_START_RUST": "0",
        })
        self.log_file = open(self.log_path, "w+", encoding="utf-8")
        self.proc = subprocess.Popen(
            ["bun", "broker.remote-hub.ts"],
            cwd=REPO_ROOT,
            env=env,
            stdout=self.log_file,
            stderr=subprocess.STDOUT,
        )
        self.base = f"http://127.0.0.1:{self.port}"
        deadline = time.time() + 15.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/health", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.1)
        else:
            raise AssertionError("broker did not become healthy in time")

    def tearDown(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.log_file.close()
        self.tmpdir.cleanup()

    def _req(self, method: str, path: str, token: str | None = HUB_TOKEN, body: dict | None = None, headers: dict | None = None) -> tuple[int, dict]:
        hdrs = dict(headers or {})
        if token is not None:
            hdrs["Authorization"] = f"Bearer {token}"
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8")
            try:
                return err.code, json.loads(raw)
            except Exception:
                return err.code, {"raw": raw}

    def test_unconfigured_and_auth_boundaries(self) -> None:
        # Unconfigured /status returns 200 configured=false + warning
        st, body = self._req("GET", "/api/integrations/gdrive/status")
        self.assertEqual(st, 200)
        self.assertFalse(body["configured"])
        self.assertFalse(body["connected"])
        self.assertTrue(body["vault_ready"])
        self.assertIn("7일", body["oauth_testing_mode_warning"])

        # Unconfigured /oauth/start (even with empty body / no Content-Type) returns 503 gdrive_not_configured
        st, body = self._req("POST", "/api/integrations/gdrive/oauth/start")
        self.assertEqual(st, 503)
        self.assertEqual(body["error"], "gdrive_not_configured")

        # Unauthenticated calls fail closed with 401
        for method, path in (
            ("GET", "/api/integrations/gdrive/status"),
            ("POST", "/api/integrations/gdrive/oauth/start"),
            ("GET", "/api/integrations/gdrive/files"),
            ("GET", f"/api/integrations/gdrive/files/{FILE_MD}/content"),
        ):
            st, _ = self._req(method, path, token=None)
            self.assertEqual(st, 401, f"{method} {path} should require auth")

        # Public OAuth callback bypasses Bearer gate and rejects missing/bad state
        st, body = self._req(
            "GET",
            "/api/integrations/gdrive/oauth/callback?code=x&state=bogus",
            token=None,
            headers={"Accept": "application/json"},
        )
        self.assertEqual(st, 400)
        self.assertEqual(body["error"], "invalid_oauth_state")

        # Mint a real bot peer token and verify 403 peer_token_forbidden on EVERY Drive route
        st, reg = self._req("POST", "/register", body={
            "pid": 45678, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "gdrive-test-bot", "logical_name": "gdrive-test-bot",
        })
        self.assertEqual(st, 200, reg)
        st, tok = self._req("POST", f"/api/peers/{reg['id']}/tokens", body={"label": "test"})
        self.assertEqual(st, 201, tok)
        bot_token = tok["token"]

        for method, path, payload in (
            ("GET", "/api/integrations/gdrive/status", None),
            ("POST", "/api/integrations/gdrive/oauth/start", {}),
            ("PATCH", "/api/integrations/gdrive/config", {"scope_mode": "all"}),
            ("DELETE", "/api/integrations/gdrive", None),
            ("GET", "/api/integrations/gdrive/folders", None),
            ("GET", "/api/integrations/gdrive/files", None),
            ("GET", f"/api/integrations/gdrive/files/{FILE_MD}/content", None),
        ):
            st, err = self._req(method, path, token=bot_token, body=payload)
            self.assertEqual(st, 403, f"bot peer token must be forbidden on {method} {path}")
            self.assertEqual(err.get("error"), "peer_token_forbidden")

        # Broker logs never contain vault master key or admin key
        self.log_file.flush()
        logs = self.log_path.read_text(encoding="utf-8", errors="ignore")
        self.assertNotIn(VAULT_MASTER, logs)
        self.assertNotIn(VAULT_ADMIN, logs)

    def test_callback_path_normalization_and_human_peer_token_rejected(self) -> None:
        # Callback normalization / method bypass attempts must never reach callback success.
        for method, path in (
            ("GET", "/api/integrations/gdrive/oauth/callback/?code=x&state=bogus"),
            ("GET", "//api/integrations/gdrive/oauth/callback?code=x&state=bogus"),
            ("GET", "/api/integrations/gdrive/oauth%2fcallback?code=x&state=bogus"),
            ("GET", "/dashboard/api/integrations/gdrive/oauth/callback?code=x&state=bogus"),
            ("POST", "/api/integrations/gdrive/oauth/callback"),
        ):
            st, body = self._req(method, path, token=None, body={} if method == "POST" else None)
            self.assertIn(st, (401, 403, 404, 415), f"{method} {path} unexpectedly returned {st}: {body}")
            self.assertNotEqual(body.get("error"), "invalid_oauth_state", f"{method} {path} reached callback handler!")

        # Mint a human-role peer token and confirm it is STILL blocked with 403 peer_token_forbidden.
        st, reg = self._req("POST", "/register", body={
            "pid": 45679, "cwd": "/tmp", "git_root": None, "tty": None,
            "summary": "human-peer", "logical_name": "human-peer",
        })
        self.assertEqual(st, 200, reg)
        st, patched = self._req("PATCH", f"/api/peers/{reg['id']}", body={"role": "human"})
        self.assertEqual(st, 200, patched)
        st, tok = self._req("POST", f"/api/peers/{reg['id']}/tokens", body={"label": "human-test"})
        self.assertEqual(st, 201, tok)
        human_peer_token = tok["token"]

        for method, path, payload in (
            ("GET", "/api/integrations/gdrive/status", None),
            ("POST", "/api/integrations/gdrive/oauth/start", {}),
            ("GET", "/api/integrations/gdrive/files", None),
            ("GET", f"/api/integrations/gdrive/files/{FILE_MD}/content", None),
        ):
            st, err = self._req(method, path, token=human_peer_token, body=payload)
            self.assertEqual(st, 403, f"human peer token must be forbidden on {method} {path}")
            self.assertEqual(err.get("error"), "peer_token_forbidden")


class GdriveGate3HardeningRegressionTests(unittest.TestCase):
    """Regression tests for Gate 3 P1/P2 findings."""

    def test_xlsx_shared_strings_amplification_and_redos_xml(self) -> None:
        # 1. Amplification bomb: 20KB string referenced by 500 x 50 = 25,000 cells.
        big_str = "Z" * 20_000
        shared_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<sst><si><t>{big_str}</t></si></sst>'
        )
        row_cells = "".join(f'<c r="A{c}" t="s"><v>0</v></c>' for c in range(1, 51))
        rows = "".join(f'<row r="{r}">{row_cells}</row>' for r in range(1, 501))
        sheet_xml = f'<?xml version="1.0" encoding="UTF-8"?><worksheet><sheetData>{rows}</sheetData></worksheet>'
        amp_xlsx = _make_zip_bytes({
            "xl/sharedStrings.xml": shared_xml.encode("utf-8"),
            "xl/worksheets/sheet1.xml": sheet_xml.encode("utf-8"),
        })

        # 2. Malformed unclosed XML (ReDoS torture tests across all XML formats).
        evil_ss = ("<si>" * 12_000).encode("utf-8")
        evil_sheet = (("<row>" + "<c>" * 5 + "<t>" * 5) * 3_000).encode("utf-8")
        evil_xlsx = _make_zip_bytes({"xl/sharedStrings.xml": evil_ss, "xl/worksheets/sheet1.xml": evil_sheet})
        evil_docx = _make_zip_bytes({"word/document.xml": ("<w:p" * 20_000).encode("utf-8")})
        evil_pptx = _make_zip_bytes({"ppt/slides/slide1.xml": ("<a:p" * 20_000).encode("utf-8")})
        evil_hwpx = _make_zip_bytes({"Contents/section0.xml": ("<hp:p" * 20_000).encode("utf-8")})
        # Gate 3 r2: unique namespace prefixes with no close tag, AND same prefix with single close at EOF
        evil_unique_ns_ss = "".join(f"<p{i}:si>" for i in range(20_000)).encode("utf-8")
        evil_single_close_ss = (("<p0:si>" * 20_000) + "</p0:si>").encode("utf-8")
        evil_unique_ns_xlsx = _make_zip_bytes({
            "xl/sharedStrings.xml": evil_unique_ns_ss,
            "xl/worksheets/sheet1.xml": b'<worksheet><sheetData><row><c t="s"><v>0</v></c></row></sheetData></worksheet>',
        })
        evil_single_close_xlsx = _make_zip_bytes({
            "xl/sharedStrings.xml": evil_single_close_ss,
            "xl/worksheets/sheet1.xml": b'<worksheet><sheetData><row><c t="s"><v>0</v></c></row></sheetData></worksheet>',
        })

        with tempfile.TemporaryDirectory() as tmpdir:
            paths = {}
            for key, data in (
                ("amp", amp_xlsx),
                ("evil_xlsx", evil_xlsx),
                ("evil_docx", evil_docx),
                ("evil_pptx", evil_pptx),
                ("evil_hwpx", evil_hwpx),
                ("evil_unique_ns_xlsx", evil_unique_ns_xlsx),
                ("evil_single_close_xlsx", evil_single_close_xlsx),
            ):
                p = Path(tmpdir) / f"{key}.zip"
                p.write_bytes(data)
                paths[key] = str(p)

            code = f"""
import {{ readFileSync }} from "node:fs";
import {{
  extractDriveContent,
  extractDocxText,
  extractPptxText,
  extractHwpxText,
  extractXlsxText,
  GDRIVE_MAX_CONTENT_CHARS,
}} from {EXTRACT_TS};

const t0 = performance.now();
const ampRes = await extractDriveContent(
  {{ mode: "media", extractor: "xlsx_xml", maxBytes: 2 * 1024 * 1024 }},
  readFileSync({json.dumps(paths["amp"])}),
);
const tAmp = performance.now() - t0;

const t1 = performance.now();
const ex = extractXlsxText(readFileSync({json.dumps(paths["evil_xlsx"])}));
const ed = extractDocxText(readFileSync({json.dumps(paths["evil_docx"])}));
const ep = extractPptxText(readFileSync({json.dumps(paths["evil_pptx"])}));
const eh = extractHwpxText(readFileSync({json.dumps(paths["evil_hwpx"])}));
const eu = extractXlsxText(readFileSync({json.dumps(paths["evil_unique_ns_xlsx"])}));
const es = extractXlsxText(readFileSync({json.dumps(paths["evil_single_close_xlsx"])}));
const tEvil = performance.now() - t1;

console.log(JSON.stringify({{
  ampLen: ampRes.content.length,
  ampTruncated: ampRes.truncated,
  ampMs: Math.round(tAmp),
  evilMs: Math.round(tEvil),
  maxChars: GDRIVE_MAX_CONTENT_CHARS,
  evilLengths: [ex.length, ed.length, ep.length, eh.length, eu.length, es.length],
}}));
"""
            res = _run_bun(code)
            self.assertTrue(res["ampTruncated"])
            self.assertEqual(res["ampLen"], res["maxChars"])
            self.assertLess(res["ampMs"], 1500, f"XLSX amplification took too long: {res['ampMs']}ms")
            self.assertLess(res["evilMs"], 1000, f"Malformed XML scan took too long: {res['evilMs']}ms")

    def test_zip_crc_zipslip_zip64_multidisk_rejected(self) -> None:
        # CRC-32 mismatch
        bad_crc = bytearray(_make_docx_bytes())
        cd_pos = bad_crc.find(b"PK\x01\x02")
        bad_crc[cd_pos + 16] ^= 0xFF

        # Zip-slip ../ entry
        zip_slip = _make_zip_bytes({"../evil.xml": b"x", "word/document.xml": b"<w:p>ok</w:p>"})

        # ZIP64 marker (totalEntries = 0xffff)
        zip64 = bytearray(_make_docx_bytes())
        eocd = zip64.rfind(b"PK\x05\x06")
        zip64[eocd + 10] = 0xFF
        zip64[eocd + 11] = 0xFF

        # Multi-disk marker (diskNo = 1)
        multidisk = bytearray(_make_docx_bytes())
        eocd2 = multidisk.rfind(b"PK\x05\x06")
        multidisk[eocd2 + 4] = 1

        with tempfile.TemporaryDirectory() as tmpdir:
            items = {
                "bad_crc": bytes(bad_crc),
                "zip_slip": zip_slip,
                "zip64": bytes(zip64),
                "multidisk": bytes(multidisk),
            }
            paths = {}
            for k, v in items.items():
                p = Path(tmpdir) / f"{k}.zip"
                p.write_bytes(v)
                paths[k] = str(p)
            code = f"""
import {{ readFileSync }} from "node:fs";
import {{ extractDocxText, ZipGuardError }} from {EXTRACT_TS};
function errCode(p: string) {{
  try {{ extractDocxText(readFileSync(p)); return "ok"; }}
  catch (e) {{ return e instanceof ZipGuardError ? e.code : String(e); }}
}}
console.log(JSON.stringify({{
  bad_crc: errCode({json.dumps(paths["bad_crc"])}),
  zip_slip: errCode({json.dumps(paths["zip_slip"])}),
  zip64: errCode({json.dumps(paths["zip64"])}),
  multidisk: errCode({json.dumps(paths["multidisk"])}),
}}));
"""
            res = _run_bun(code)
            self.assertEqual(res["bad_crc"], "zip_crc_mismatch")
            self.assertEqual(res["zip_slip"], "zip_invalid_entry_name")
            self.assertEqual(res["zip64"], "zip_invalid")
            self.assertEqual(res["multidisk"], "zip_invalid")

    def test_ancestor_guards_redirect_chunked_singleflight_vault_acl_and_callbacks(self) -> None:
        # Custom mock Google server exercising cycle, depth>10, lookup>30, trashed allowed/intermediate,
        # 302 redirect, chunked oversize stream, 502 folder_id error, revoke=500, and single-flight /token.
        allowed_ok = "1AllowedActive00001"
        allowed_trashed = "1AllowedTrashed0002"
        cycle_a = "1CycleNodeA00000003"
        cycle_b = "1CycleNodeB00000004"
        file_cycle = "1FileInCycle0000005"
        file_deep = "1FileTooDeep0000006"
        file_fanout = "1FileFanout00000007"
        mid_trashed = "1MidTrashed00000008"
        file_mid_trashed = "1FileMidTrashed0009"
        file_direct_trashed_parent = "1FileAllowedTrash10"
        file_redirect = "1FileRedirect000011"
        file_chunked = "1FileChunkedBig0012"
        folder_502 = "1FolderReturns50213"

        graph: dict[str, dict] = {
            allowed_ok: {"id": allowed_ok, "name": "Ok", "mimeType": "application/vnd.google-apps.folder", "parents": [], "trashed": False},
            allowed_trashed: {"id": allowed_trashed, "name": "TrashedRoot", "mimeType": "application/vnd.google-apps.folder", "parents": [], "trashed": True},
            cycle_a: {"id": cycle_a, "name": "A", "mimeType": "application/vnd.google-apps.folder", "parents": [cycle_b], "trashed": False},
            cycle_b: {"id": cycle_b, "name": "B", "mimeType": "application/vnd.google-apps.folder", "parents": [cycle_a], "trashed": False},
            file_cycle: {"id": file_cycle, "name": "cyc.txt", "mimeType": "text/plain", "parents": [cycle_a], "trashed": False},
            mid_trashed: {"id": mid_trashed, "name": "Mid", "mimeType": "application/vnd.google-apps.folder", "parents": [allowed_ok], "trashed": True},
            file_mid_trashed: {"id": file_mid_trashed, "name": "mt.txt", "mimeType": "text/plain", "parents": [mid_trashed], "trashed": False},
            file_direct_trashed_parent: {"id": file_direct_trashed_parent, "name": "dt.txt", "mimeType": "text/plain", "parents": [allowed_trashed], "trashed": False},
            file_redirect: {"id": file_redirect, "name": "redir.txt", "mimeType": "text/plain", "parents": [allowed_ok], "trashed": False},
            file_chunked: {"id": file_chunked, "name": "big.txt", "mimeType": "text/plain", "parents": [allowed_ok], "trashed": False},
        }
        # Depth chain of 13 folders ending at allowed_ok (>10 depth cap)
        prev = allowed_ok
        for i in range(1, 14):
            nid = f"1DeepChainNode{i:05d}"
            graph[nid] = {"id": nid, "name": f"D{i}", "mimeType": "application/vnd.google-apps.folder", "parents": [prev], "trashed": False}
            prev = nid
        graph[file_deep] = {"id": file_deep, "name": "deep.txt", "mimeType": "text/plain", "parents": [prev], "trashed": False}
        # Fanout of 35 parents (>30 lookup cap) where the 35th parent links to allowed_ok (must fail closed at cap=30)
        fan_parents = []
        for i in range(1, 36):
            nid = f"1FanoutNode{i:08d}"
            graph[nid] = {
                "id": nid,
                "name": f"F{i}",
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [allowed_ok] if i == 35 else [],
                "trashed": False,
            }
            fan_parents.append(nid)
        graph[file_fanout] = {"id": file_fanout, "name": "fan.txt", "mimeType": "text/plain", "parents": fan_parents, "trashed": False}

        counters = {"refresh": 0, "revoke_status": 500}
        lock = threading.Lock()

        class H(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, obj: dict) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                form = dict(urllib.parse.parse_qsl(self.rfile.read(length).decode("utf-8")))
                if self.path == "/token":
                    if form.get("grant_type") == "authorization_code":
                        self._send_json(200, {
                            "access_token": ACCESS_TOKEN_1,
                            "refresh_token": REFRESH_TOKEN,
                            "expires_in": 3600,
                            "id_token": _make_fake_id_token("ceo@gmail.com"),
                        })
                        return
                    if form.get("grant_type") == "refresh_token":
                        time.sleep(0.15)  # force overlap for single-flight check
                        with lock:
                            counters["refresh"] += 1
                        self._send_json(200, {"access_token": ACCESS_TOKEN_2, "expires_in": 3600})
                        return
                if self.path == "/revoke":
                    self._send_json(counters["revoke_status"], {"error": "server_error"})
                    return
                self._send_json(404, {})

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if parsed.path == f"/drive/v3/files/{folder_502}":
                    self._send_json(502, {"error": "bad_gateway"})
                    return
                if parsed.path.startswith("/drive/v3/files/"):
                    fid = parsed.path[len("/drive/v3/files/"):]
                    if qs.get("alt", [""])[0] == "media":
                        if fid == file_redirect:
                            self.send_response(302)
                            self.send_header("Location", "http://127.0.0.1:9/evil")
                            self.end_headers()
                            return
                        if fid == file_chunked:
                            # Send chunked transfer with NO Content-Length exceeding 512 KB.
                            self.send_response(200)
                            self.send_header("Content-Type", "text/plain")
                            self.send_header("Transfer-Encoding", "chunked")
                            self.end_headers()
                            chunk = b"A" * (64 * 1024)
                            for _ in range(12):  # 768 KB > 512 KB limit
                                try:
                                    self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                                    self.wfile.flush()
                                except BrokenPipeError:
                                    break
                            try:
                                self.wfile.write(b"0\r\n\r\n")
                            except BrokenPipeError:
                                pass
                            return
                        data = b"ok-content"
                        self.send_response(200)
                        self.send_header("Content-Type", "text/plain")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return
                    item = graph.get(fid)
                    if not item:
                        self._send_json(404, {"error": "not_found"})
                        return
                    self._send_json(200, item)
                    return
                self._send_json(404, {})

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        origin = f"http://127.0.0.1:{srv.server_port}"
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                code = f"""
import {{ Database }} from "bun:sqlite";
import {{ createVaultModule, VaultHttpError }} from {VAULT_TS};
import {{ createGdriveModule }} from {GDRIVE_TS};

const db = new Database(":memory:");
db.run("CREATE TABLE hub_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
const env: Record<string, string | undefined> = {{
  CLAUDE_PEERS_HUB_TOKEN: {json.dumps(HUB_TOKEN)},
  CLAUDE_PEERS_VAULT_ADMIN_KEY: {json.dumps(VAULT_ADMIN)},
  CLAUDE_PEERS_VAULT_MASTER_KEY: {json.dumps(VAULT_MASTER)},
  GOOGLE_DRIVE_CLIENT_ID: {json.dumps(CLIENT_ID)},
  GOOGLE_DRIVE_CLIENT_SECRET: {json.dumps(CLIENT_SECRET)},
}};
let clockMs = Date.parse("2026-12-25T12:00:00Z");
const vault = createVaultModule({{ db, hubId: "default", env, dbDir: {json.dumps(tmpdir)} }});
const gdrive = createGdriveModule({{
  db, hubId: "default", vault, env,
  now: () => new Date(clockMs),
  hubToken: {json.dumps(HUB_TOKEN)},
  isHubToken: (tok) => tok === {json.dumps(HUB_TOKEN)},
  isHubAuthenticated: (req) => req.headers.get("Authorization") === "Bearer " + {json.dumps(HUB_TOKEN)},
  isBotPeerTokenCaller: () => false,
  inferPublicOrigin: (req, url) => req.headers.get("Origin") || "http://127.0.0.1:7899",
  authUrl: {json.dumps(origin + "/auth")},
  oauthOrigin: {json.dumps(origin)},
  apiOrigin: {json.dumps(origin)},
  allowInsecureTestOrigins: true,
}});

// authEndpoint origin pinning in production mode must reject non-Google auth URL
let badAuthErr = false;
try {{
  createGdriveModule({{
    db, hubId: "default", vault, env,
    isHubAuthenticated: () => false,
    isBotPeerTokenCaller: () => false,
    inferPublicOrigin: () => "https://hub.example.com",
    authUrl: "https://evil.example.com/auth",
  }});
}} catch {{
  badAuthErr = true;
}}

async function call(method: string, path: string, opts: any = {{}}) {{
  const headers = new Headers(opts.headers || {{}});
  if (opts.auth !== false && !headers.has("Authorization")) {{
    headers.set("Authorization", "Bearer " + {json.dumps(HUB_TOKEN)});
  }}
  if (opts.body !== undefined && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  const url = new URL("http://127.0.0.1:7899" + path);
  const req = new Request(url.toString(), {{
    method, headers, body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
  }});
  const res = method === "GET" && url.pathname === "/api/integrations/gdrive/oauth/callback"
    ? await gdrive.handleOAuthCallback(req, url)
    : await gdrive.handleRoute(req, url, url.pathname, method);
  const text = await res!.text();
  let json = null;
  try {{ json = JSON.parse(text); }} catch {{}}
  return {{ status: res!.status, text, json, headers: Object.fromEntries(res!.headers.entries()) }};
}}

// Origin header must NOT poison fallback redirect_uri
const sPoison = await call("POST", "/api/integrations/gdrive/oauth/start", {{
  headers: {{ Origin: "https://attacker.example" }},
}});
const stateExpired = new URL(sPoison.json.auth_url).searchParams.get("state")!;
const redirectUsed = sPoison.json.redirect_uri;

// Invalid explicit redirect URI rejected
env.GOOGLE_DRIVE_REDIRECT_URI = "http://evil.example.com/cb";
const badRedirectRes = await call("POST", "/api/integrations/gdrive/oauth/start");
delete env.GOOGLE_DRIVE_REDIRECT_URI;

// Expired state (>10m) rejected
clockMs += 11 * 60_000;
const cbExpired = await call("GET", "/api/integrations/gdrive/oauth/callback?code=c&state=" + encodeURIComponent(stateExpired), {{
  auth: false,
  headers: {{ Accept: "text/html" }},
}});

// access_denied error callback consumes state + sets Referrer-Policy: no-referrer
const sDeny = await call("POST", "/api/integrations/gdrive/oauth/start");
const stateDeny = new URL(sDeny.json.auth_url).searchParams.get("state")!;
const cbDeny = await call("GET", "/api/integrations/gdrive/oauth/callback?error=access_denied&state=" + encodeURIComponent(stateDeny), {{
  auth: false,
  headers: {{ Accept: "text/html" }},
}});
const cbDenyReplay = await call("GET", "/api/integrations/gdrive/oauth/callback?code=c&state=" + encodeURIComponent(stateDeny), {{
  auth: false,
  headers: {{ Accept: "application/json" }},
}});

// Complete real connect
const sOk = await call("POST", "/api/integrations/gdrive/oauth/start");
const stateOk = new URL(sOk.json.auth_url).searchParams.get("state")!;
const cbOk = await call("GET", "/api/integrations/gdrive/oauth/callback?code=c&state=" + encodeURIComponent(stateOk), {{
  auth: false,
  headers: {{ Accept: "text/html" }},
}});

// Vault ACL protection on internal gdrive-refresh-token entry
const entry = vault.getInternalEntryByName("gdrive-refresh-token")!;
let vaultPatchErr = "";
try {{
  vault.patchEntry(entry.id, {{ allow_proxy: true, allow_lease: true, allowed_bots: ["evil"] }});
}} catch (e) {{
  vaultPatchErr = e instanceof VaultHttpError ? `${{e.status}}:${{e.code}}` : String(e);
}}

// Configure folders directly (bypass folder validation for allowed_trashed to test runtime guard)
db.run("UPDATE gdrive_connections SET scope_mode = 'folders', allowed_folder_ids_json = ? WHERE hub_id = 'default'", [
  JSON.stringify([{json.dumps(allowed_ok)}, {json.dumps(allowed_trashed)}]),
]);

const resCycle = (await call("GET", "/api/integrations/gdrive/files/{file_cycle}/content")).status;
const resDeep = (await call("GET", "/api/integrations/gdrive/files/{file_deep}/content")).status;
const resFanout = (await call("GET", "/api/integrations/gdrive/files/{file_fanout}/content")).status;
const resMidTrashed = (await call("GET", "/api/integrations/gdrive/files/{file_mid_trashed}/content")).status;
const resDirectTrashed = (await call("GET", "/api/integrations/gdrive/files/{file_direct_trashed_parent}/content")).status;
const resRedirect = await call("GET", "/api/integrations/gdrive/files/{file_redirect}/content");
const resChunked = await call("GET", "/api/integrations/gdrive/files/{file_chunked}/content");
const resFolder502 = (await call("GET", "/api/integrations/gdrive/files?folder_id={folder_502}")).status;

// Concurrent single-flight refresh (5 simultaneous calls after expiry)
clockMs += 3600 * 1000;
const sfStatuses = await Promise.all([
  call("GET", "/api/integrations/gdrive/files/{file_cycle}/content"),
  call("GET", "/api/integrations/gdrive/files/{file_deep}/content"),
  call("GET", "/api/integrations/gdrive/files/{file_mid_trashed}/content"),
  call("GET", "/api/integrations/gdrive/files/{file_cycle}/content"),
  call("GET", "/api/integrations/gdrive/files/{file_deep}/content"),
]);

// Disconnect when /revoke returns 500 still clears Vault + DB
const disc = await call("DELETE", "/api/integrations/gdrive");
const vaultCount = (db.query("SELECT COUNT(*) AS n FROM secret_vault_entries").get() as any).n;
const connCount = (db.query("SELECT COUNT(*) AS n FROM gdrive_connections").get() as any).n;

console.log(JSON.stringify({{
  badAuthErr,
  redirectUsed,
  badRedirectStatus: badRedirectRes.status,
  badRedirectError: badRedirectRes.json?.error,
  cbExpiredStatus: cbExpired.status,
  cbExpiredRefPolicy: cbExpired.headers["referrer-policy"],
  cbDenyStatus: cbDeny.status,
  cbDenyRefPolicy: cbDeny.headers["referrer-policy"],
  cbDenyReplayStatus: cbDenyReplay.status,
  cbOkStatus: cbOk.status,
  cbOkRefPolicy: cbOk.headers["referrer-policy"],
  vaultPatchErr,
  resCycle, resDeep, resFanout, resMidTrashed, resDirectTrashed,
  resRedirectStatus: resRedirect.status,
  resRedirectError: resRedirect.json?.error,
  resChunkedStatus: resChunked.status,
  resChunkedError: resChunked.json?.error,
  resFolder502,
  sfAll403: sfStatuses.every((r) => r.status === 403),
  discStatus: disc.status,
  discRevoked: disc.json?.revoked,
  vaultCount,
  connCount,
}}));
"""
                res = _run_bun(code)
                self.assertTrue(res["badAuthErr"])
                self.assertEqual(res["redirectUsed"], "http://127.0.0.1:7899/api/integrations/gdrive/oauth/callback")
                self.assertEqual(res["badRedirectStatus"], 500)
                self.assertEqual(res["badRedirectError"], "invalid_redirect_uri")
                self.assertEqual(res["cbExpiredStatus"], 400)
                self.assertEqual(res["cbExpiredRefPolicy"], "no-referrer")
                self.assertEqual(res["cbDenyStatus"], 400)
                self.assertEqual(res["cbDenyRefPolicy"], "no-referrer")
                self.assertEqual(res["cbDenyReplayStatus"], 400)
                self.assertEqual(res["cbOkStatus"], 200)
                self.assertEqual(res["cbOkRefPolicy"], "no-referrer")
                self.assertEqual(res["vaultPatchErr"], "403:internal_vault_entry_protected")
                self.assertEqual(res["resCycle"], 403)
                self.assertEqual(res["resDeep"], 403)
                self.assertEqual(res["resFanout"], 403)
                self.assertEqual(res["resMidTrashed"], 403)
                self.assertEqual(res["resDirectTrashed"], 403)
                self.assertEqual(res["resRedirectStatus"], 502)
                self.assertEqual(res["resRedirectError"], "upstream_redirect_blocked")
                self.assertEqual(res["resChunkedStatus"], 413)
                self.assertEqual(res["resChunkedError"], "file_too_large")
                self.assertEqual(res["resFolder502"], 502)
                self.assertTrue(res["sfAll403"])
                self.assertEqual(counters["refresh"], 1, f"Expected single-flight refresh=1, got {counters['refresh']}")
                self.assertEqual(res["discStatus"], 200)
                self.assertFalse(res["discRevoked"])
                self.assertEqual(res["vaultCount"], 0)
                self.assertEqual(res["connCount"], 0)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
