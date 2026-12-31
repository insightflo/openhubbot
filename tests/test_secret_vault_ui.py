"""Web Secret Vault UI and secret/vault_lease approval UX tests.

Covers:
- Static UI hygiene: authored dashboard module line caps, zero innerHTML /
  em dash regressions in ``80-secret-vault.js`` and ``12-approval-forms.js``,
  dashboard build parity under both Bun and Node, and bundle inclusion of the
  Secret Vault dialogs/module.
- Real headless Chrome CDP scenarios against the bundled ``dashboard.html``:
  Vault modal trigger/locked state, admin session token kept strictly in memory,
  unlock + entries with masked hints, bot key one-time raw reveal + copy,
  leases with revoke, audit log tab, entry create/rotate/delete with
  ``X-Vault-Admin-Token``, secret field approval card with eye toggle and inline
  admin unlock, vault_lease read-only untrusted-reason framing, and responsive
  layout at 390px and 1280px with zero console/page errors.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_PATH = ROOT / "dashboard.html"
DASHBOARD_DIR = ROOT / "web" / "dashboard"
SECRET_VAULT_JS = DASHBOARD_DIR / "js" / "80-secret-vault.js"
APPROVAL_FORMS_JS = DASHBOARD_DIR / "js" / "12-approval-forms.js"
HYBRID_CSS = DASHBOARD_DIR / "styles" / "36-hybrid-bot-ui.css"
EM_DASH = "\u2014"

VAULT_ADMIN_KEY = "admin-key-secret"
VAULT_SESSION_TOKEN = "vault-admin-session-token-777"
INITIAL_ENTRY_PLAINTEXT = "PLAINTEXT-OPENAI-DO-NOT-LEAK"
CREATE_ENTRY_PLAINTEXT = "sk-super-secret-value-9999"
ROTATE_ENTRY_PLAINTEXT = "sk-rotated-secret-7777"
SECRET_APPROVAL_PLAINTEXT = "sk-chat-secret-PLAINTEXT-42"


def _utc_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _find_chrome_binary() -> str | None:
    env_bin = os.environ.get("CHROME_BIN") or os.environ.get("CHROMIUM_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return str(cand)
    return None


def _make_base_fixture() -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    peers = [
        {
            "id": "me",
            "role": "human",
            "alias": "대표님",
            "status": "online",
            "registered_at": _utc_iso(now - timedelta(days=30)),
            "last_seen": _utc_iso(now),
        },
        {
            "id": "bot",
            "role": "bot",
            "alias": "승인봇",
            "status": "online",
            "registered_at": _utc_iso(now - timedelta(days=3)),
            "last_seen": _utc_iso(now),
        },
    ]
    messages = [
        {
            "id": 601,
            "from_id": "bot",
            "to_id": "me",
            "text": "[승인요청 #501] 시크릿 저장 승인",
            "sent_at": _utc_iso(now - timedelta(minutes=3)),
            "delivered": True,
            "room_id": "direct:bot",
        },
        {
            "id": 602,
            "from_id": "bot",
            "to_id": "me",
            "text": "[승인요청 #502] 볼트 임대 승인",
            "sent_at": _utc_iso(now - timedelta(minutes=2)),
            "delivered": True,
            "room_id": "direct:bot",
        },
    ]
    approvals = [
        {
            "id": 501,
            "status": "pending",
            "title": "시크릿 저장 승인",
            "summary": "API 키를 볼트에 저장합니다.",
            "requester_id": "bot",
            "relay_message_id": 601,
            "fields": [
                {
                    "id": "api_key",
                    "label": "OpenAI API 키",
                    "type": "secret",
                    "vault_name": "openai_api_key",
                    "service_hint": "api.openai.com",
                    "required": True,
                }
            ],
        },
        {
            "id": 502,
            "status": "pending",
            "title": "볼트 임대 승인",
            "summary": "1회성 임대 요청",
            "requester_id": "bot",
            "relay_message_id": 602,
            "vault_lease": {
                "entry_name": "openai_api_key",
                "bot_id": "bot",
                "ttl_seconds": 120,
                "reason": "배포 스크립트에서 API 키 필요",
            },
        },
    ]
    vault = {
        "entries": [
            {
                "id": 1,
                "name": "openai_api_key",
                "label": "OpenAI 운영 키",
                "kind": "api_key",
                "service_hint": "api.openai.com",
                "allow_subdomains": False,
                "inject_header": "Authorization",
                "inject_prefix": "Bearer ",
                "username": "svc-user",
                "hint": "\u2022\u2022\u2022\u20221234",
                "value": INITIAL_ENTRY_PLAINTEXT,
                "allowed_bots": ["bot"],
                "allow_proxy": True,
                "allow_lease": True,
            }
        ],
        "bot_keys": [
            {
                "id": 1,
                "bot_id": "bot",
                "label": "기존 봇 키",
                "key_prefix": "vbt_old1",
                "status": "active",
                "created_at": _utc_iso(now - timedelta(days=1)),
            }
        ],
        "leases": [
            {
                "id": 1,
                "entry_name": "openai_api_key",
                "bot_id": "bot",
                "status": "active",
                "ttl_seconds": 300,
                "expires_at": _utc_iso(now + timedelta(minutes=10)),
            }
        ],
        "audit": [
            {
                "action": "secret.read",
                "entry_name": "openai_api_key",
                "bot_id": "bot",
                "actor": "bot",
                "detail": "프록시 조회",
                "timestamp": _utc_iso(now - timedelta(minutes=5)),
            }
        ],
    }
    return {
        "peers": peers,
        "messages": messages,
        "approvals": approvals,
        "vault": vault,
    }


# Test-only bridge appended to the served dashboard copy right before the bundling
# IIFE closes. It exposes live closure bindings (same objects/functions as production)
# without touching dashboard.html in the repository.
_TEST_BRIDGE_JS = """/* Secret Vault CDP test bridge - served copy only, never in repo build. */
(function () {
 if (globalThis.__vaultTest) return;
 const bridge = {};
 Object.defineProperties(bridge, {
  displayed: { get() { return displayed; }, set(v) { displayed = v; } },
  getToken: { value: getVaultAdminToken },
  getVaultData: { value: () => vaultData },
  ensureVaultAdminUnlocked: { value: ensureVaultAdminUnlocked },
  openSecretVaultDialog: { value: openSecretVaultDialog },
  refreshSecretVaultDialog: { value: refreshSecretVaultDialog },
  renderApprovalCard: { value: renderApprovalCard },
  renderApprovalOptionsForm: { value: renderApprovalOptionsForm },
  renderApprovalFieldsForm: { value: renderApprovalFieldsForm },
  submitApprovalDecision: { value: submitApprovalDecision },
  approvalRequiresVaultAdmin: { value: approvalRequiresVaultAdmin },
  clearApprovalSecretInputs: { value: clearApprovalSecretInputs },
  openMessengerRoom: { value: openMessengerRoom },
 });
 Object.defineProperty(globalThis, '__vaultTest', { value: bridge, configurable: false, enumerable: false, writable: false });
})();
"""


def _dashboard_test_bytes() -> bytes:
    html = DASHBOARD_PATH.read_text(encoding="utf-8")
    anchor = "})();\n</script>"
    idx = html.rfind(anchor)
    if idx == -1:
        raise AssertionError("dashboard.html: cannot locate closing bundling-IIFE anchor")
    patched = html[:idx] + _TEST_BRIDGE_JS + html[idx:]
    return patched.encode("utf-8")


def _mask_hint(value: Any) -> str:
    raw = str(value or "")
    tail = raw[-4:] if len(raw) >= 4 else raw
    return "\u2022\u2022\u2022\u2022" + tail


_VAULT_FORBIDDEN_HEADER_NAMES = frozenset(
    {
        "host",
        "content-length",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "accept-encoding",
        "te",
        "trailer",
        "upgrade",
        "range",
        "if-range",
    }
)


def _validate_inject_header(raw: Any) -> str | None:
    """Mirror broker/vault.ts validateVaultInjectHeader()."""
    if raw is None:
        value = "Authorization"
    elif isinstance(raw, str):
        value = raw.strip()
    else:
        return None
    if not value:
        return None
    if not re.fullmatch(r"[A-Za-z0-9-]{1,80}", value):
        return None
    lower = value.lower()
    if lower in _VAULT_FORBIDDEN_HEADER_NAMES or lower.startswith("proxy-"):
        return None
    return value


def _make_handler(fixture: dict[str, Any], stop_event: threading.Event):
    dashboard_bytes = _dashboard_test_bytes()
    lock = threading.Lock()
    state: dict[str, Any] = {
        "approvals": copy.deepcopy(fixture["approvals"]),
        "vault": copy.deepcopy(fixture["vault"]),
        "payloads": [],
        "requests": [],
        "next_key": 2,
        "next_entry": 2,
        "admin_key_source": "env",
        "admin_key_value": VAULT_ADMIN_KEY,
        "session_token": VAULT_SESSION_TOKEN,
        "session_seq": 1,
        "hub_token_ready": True,
        "master_key_state": "ready",
    }

    def reset_state() -> None:
        with lock:
            now = datetime.now(timezone.utc)
            state["approvals"] = copy.deepcopy(fixture["approvals"])
            vault = copy.deepcopy(fixture["vault"])
            for lease in vault.get("leases", []):
                if lease.get("status") == "active":
                    lease["expires_at"] = _utc_iso(now + timedelta(minutes=10))
            state["vault"] = vault
            state["payloads"] = []
            state["requests"] = []
            state["next_key"] = 2
            state["next_entry"] = 2
            state["admin_key_source"] = "env"
            state["admin_key_value"] = VAULT_ADMIN_KEY
            state["session_token"] = VAULT_SESSION_TOKEN
            state["session_seq"] = 1
            state["hub_token_ready"] = True
            state["master_key_state"] = "ready"

    def approval_needs_vault_admin(target: dict[str, Any]) -> bool:
        if isinstance(target.get("vault_lease"), dict):
            return True
        fields = target.get("fields")
        if not isinstance(fields, list):
            return False
        return any(
            isinstance(field, dict) and str(field.get("type") or "").strip().lower() == "secret"
            for field in fields
        )

    class GatewayHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _json(self, obj: Any, status: int = 200) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if not raw:
                return {}
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}

        def _auth_headers(self) -> dict[str, Any]:
            return {
                "x-vault-admin-token": self.headers.get("X-Vault-Admin-Token"),
                "authorization": self.headers.get("Authorization"),
            }

        def _record(self, method: str, path: str, body: Any) -> None:
            with lock:
                state["requests"].append(
                    {
                        "method": method,
                        "path": path,
                        "headers": self._auth_headers(),
                        "body": copy.deepcopy(body) if body is not None else None,
                    }
                )

        def _has_admin_token(self) -> bool:
            return self.headers.get("X-Vault-Admin-Token") == state["session_token"]

        def _require_admin(self) -> bool:
            if self._has_admin_token():
                return True
            self._json({"error": "vault_admin_required"}, status=401)
            return False

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            body = self._read_json()
            if path == "/__test_mode":
                with lock:
                    if "source" in body:
                        state["admin_key_source"] = str(body["source"])
                    if "hub_token_ready" in body:
                        state["hub_token_ready"] = bool(body["hub_token_ready"])
                    if "master_key_state" in body:
                        state["master_key_state"] = str(body["master_key_state"])
                    if "admin_key_value" in body:
                        state["admin_key_value"] = str(body["admin_key_value"])
                self._json({"ok": True})
                return
            if path.startswith("/api/"):
                self._record("POST", path, body)

            if path == "/api/auth/session":
                self._json({"ok": True, "expires_in": 3600})
                return
            if path == "/api/vault/admin-key/setup":
                with lock:
                    src = state["admin_key_source"]
                    if src == "env":
                        self._json({"error": "vault_admin_key_env_locked"}, status=409)
                        return
                    if src == "db":
                        self._json({"error": "vault_admin_key_already_configured"}, status=409)
                        return
                    new_key = str(body.get("new_admin_key") or "").strip()
                    confirm_key = str(body.get("confirm_admin_key") or "").strip() if "confirm_admin_key" in body else new_key
                    if len(new_key) < 16:
                        self._json({"error": "admin_key_too_short"}, status=400)
                        return
                    if new_key != confirm_key:
                        self._json({"error": "admin_key_mismatch"}, status=400)
                        return
                    state["admin_key_source"] = "db"
                    state["admin_key_value"] = new_key
                    state["session_seq"] += 1
                    tok = f"vault-session-setup-{state['session_seq']}"
                    state["session_token"] = tok
                expires = _utc_iso(datetime.now(timezone.utc) + timedelta(minutes=30))
                self._json({"ok": True, "source": "db", "token": tok, "expires_at": expires}, status=201)
                return
            if path == "/api/vault/admin-key/change":
                with lock:
                    src = state["admin_key_source"]
                    if src == "env":
                        self._json({"error": "vault_admin_key_env_locked"}, status=409)
                        return
                    if src == "none":
                        self._json({"error": "vault_admin_key_not_configured"}, status=409)
                        return
                    cur = str(body.get("current_admin_key") or "").strip()
                    new_key = str(body.get("new_admin_key") or "").strip()
                    confirm_key = str(body.get("confirm_admin_key") or "").strip() if "confirm_admin_key" in body else new_key
                    if cur != state["admin_key_value"]:
                        self._json({"error": "vault_human_auth_required", "admin_key_source": "db"}, status=403)
                        return
                    if len(new_key) < 16:
                        self._json({"error": "admin_key_too_short"}, status=400)
                        return
                    if new_key != confirm_key:
                        self._json({"error": "admin_key_mismatch"}, status=400)
                        return
                    if new_key == cur:
                        self._json({"error": "same_as_current"}, status=400)
                        return
                    state["admin_key_value"] = new_key
                    state["session_seq"] += 1
                    tok = f"vault-session-rotated-{state['session_seq']}"
                    state["session_token"] = tok
                expires = _utc_iso(datetime.now(timezone.utc) + timedelta(minutes=30))
                self._json({"ok": True, "source": "db", "token": tok, "expires_at": expires})
                return
            if path == "/api/vault/unlock":
                with lock:
                    if state["admin_key_source"] == "none":
                        self._json({"error": "vault_unconfigured", "admin_key_source": "none"}, status=503)
                        return
                    if str(body.get("admin_key") or "") != state["admin_key_value"]:
                        self._json({"error": "invalid_admin_key", "admin_key_source": state["admin_key_source"]}, status=403)
                        return
                    tok = state["session_token"]
                expires = _utc_iso(datetime.now(timezone.utc) + timedelta(minutes=30))
                self._json({"ok": True, "token": tok, "expires_at": expires})
                return

            if path == "/api/vault/entries":
                if not self._require_admin():
                    return
                if "proxy" in body or "lease" in body:
                    self._json({"error": "invalid_request", "message": "Use allow_proxy/allow_lease"}, status=400)
                    return
                validated_header = _validate_inject_header(body.get("inject_header"))
                if validated_header is None:
                    self._json({"error": "invalid_inject_header"}, status=400)
                    return
                with lock:
                    entries = state["vault"]["entries"]
                    if any(e.get("name") == str(body.get("name") or "").strip() for e in entries):
                        self._json({"error": "vault_entry_exists"}, status=409)
                        return
                    entry_id = int(state["next_entry"])
                    state["next_entry"] = entry_id + 1
                    entry = {
                        "id": entry_id,
                        "name": str(body.get("name") or "").strip(),
                        "label": str(body.get("label") or "").strip(),
                        "kind": str(body.get("kind") or "").strip(),
                        "service_hint": str(body.get("service_hint") or "").strip(),
                        "allow_subdomains": bool(body.get("allow_subdomains")),
                        "inject_header": validated_header,
                        "inject_prefix": str(body.get("inject_prefix") if "inject_prefix" in body else "Bearer "),
                        "username": body.get("username"),
                        "hint": _mask_hint(body.get("value")),
                        "allowed_bots": [str(b) for b in (body.get("allowed_bots") or []) if b],
                        "allow_proxy": bool(body.get("allow_proxy")),
                        "allow_lease": bool(body.get("allow_lease")),
                    }
                    entries.append(entry)
                self._json({"ok": True, "entry": entry}, status=201)
                return

            if path == "/api/vault/bot-keys":
                if not self._require_admin():
                    return
                with lock:
                    idx = int(state["next_key"])
                    state["next_key"] = idx + 1
                    raw_key = "vbt_onetime_%d_rawkey" % idx
                    item = {
                        "id": idx,
                        "bot_id": str(body.get("bot_id") or "").strip(),
                        "label": str(body.get("label") or "").strip(),
                        "key_prefix": raw_key[:10],
                        "created_at": _utc_iso(datetime.now(timezone.utc)),
                        "revoked_at": None,
                    }
                    state["vault"]["bot_keys"].append(item)
                response = {"ok": True, "id": idx, "key": raw_key}
                response.update(copy.deepcopy(item))
                self._json(response, status=201)
                return


            match = re.fullmatch(r"/api/vault/leases/([^/]+)/revoke", path)
            if match:
                if not self._require_admin():
                    return
                lease_id = unquote(match.group(1))
                with lock:
                    for item in state["vault"]["leases"]:
                        if str(item.get("id")) == lease_id:
                            item["status"] = "revoked"
                            item["revoked_at"] = _utc_iso(datetime.now(timezone.utc))
                self._json({"ok": True})
                return

            match = re.fullmatch(r"/api/approvals/(\d+)/(decide|cancel)", path)
            if match:
                ap_id = int(match.group(1))
                action = match.group(2)
                with lock:
                    target = next(
                        (a for a in state["approvals"] if int(a.get("id", 0)) == ap_id), None
                    )
                    if action == "decide":
                        decision = str(body.get("decision") or "pending").strip().lower()
                        if (
                            target is not None
                            and approval_needs_vault_admin(target)
                            and not self._has_admin_token()
                        ):
                            self._json({"error": "vault_admin_required"}, status=403)
                            return
                        state["payloads"].append(
                            {
                                "approval_id": ap_id,
                                "payload": copy.deepcopy(body),
                                "headers": self._auth_headers(),
                            }
                        )
                        if target is not None:
                            target["status"] = (
                                decision if decision in ("approved", "rejected", "revised") else "pending"
                            )
                            for key in ("answers", "selected_options", "other_text", "selected_option"):
                                if key in body:
                                    target[key] = copy.deepcopy(body[key])
                            if isinstance(body.get("note"), str) and body["note"].strip():
                                target["decision_note"] = body["note"].strip()
                            target["decided_at"] = _utc_iso(datetime.now(timezone.utc))
                    else:
                        state["payloads"].append(
                            {"approval_id": ap_id, "payload": copy.deepcopy(body), "headers": self._auth_headers()}
                        )
                        if target is not None:
                            target["status"] = "cancelled"
                self._json({"ok": True})
                return

            self._json({"error": "not_found"}, status=404)

        def do_PUT(self) -> None:
            path = urlparse(self.path).path
            body = self._read_json()
            if path.startswith("/api/"):
                self._record("PUT", path, body)
            self._json({"error": "not_found"}, status=404)

        def do_PATCH(self) -> None:
            path = urlparse(self.path).path
            body = self._read_json()
            if path.startswith("/api/"):
                self._record("PATCH", path, body)
            match = re.fullmatch(r"/api/vault/entries/(\d+)", path)
            if match:
                if not self._require_admin():
                    return
                if "proxy" in body or "lease" in body:
                    self._json({"error": "invalid_request", "message": "Use allow_proxy/allow_lease"}, status=400)
                    return
                entry_id = int(match.group(1))
                validated_header = None
                if "inject_header" in body:
                    validated_header = _validate_inject_header(body.get("inject_header"))
                    if validated_header is None:
                        self._json({"error": "invalid_inject_header"}, status=400)
                        return
                with lock:
                    entry = next((e for e in state["vault"]["entries"] if int(e.get("id", -1)) == entry_id), None)
                    if entry is None:
                        self._json({"error": "vault_entry_not_found"}, status=404)
                        return
                    for field in (
                        "label",
                        "kind",
                        "service_hint",
                        "inject_prefix",
                    ):
                        if field in body:
                            entry[field] = str(body.get(field) or "").strip()
                    if "inject_header" in body:
                        entry["inject_header"] = validated_header
                    if "username" in body:
                        entry["username"] = body.get("username")
                    if "allow_subdomains" in body:
                        entry["allow_subdomains"] = bool(body.get("allow_subdomains"))
                    if "allow_proxy" in body:
                        entry["allow_proxy"] = bool(body.get("allow_proxy"))
                    if "allow_lease" in body:
                        entry["allow_lease"] = bool(body.get("allow_lease"))
                    if "allowed_bots" in body:
                        entry["allowed_bots"] = [str(b) for b in (body.get("allowed_bots") or []) if b]
                    if body.get("value"):
                        entry["hint"] = _mask_hint(body.get("value"))
                    result = copy.deepcopy(entry)
                self._json({"ok": True, "entry": result})
                return
            self._json({"error": "not_found"}, status=404)

        def do_DELETE(self) -> None:
            path = urlparse(self.path).path
            if path.startswith("/api/"):
                self._record("DELETE", path, None)
            if path == "/api/auth/session":
                self._json({"ok": True})
                return
            match = re.fullmatch(r"/api/vault/entries/(\d+)", path)
            if match:
                if not self._require_admin():
                    return
                entry_id = int(match.group(1))
                with lock:
                    entries = state["vault"]["entries"]
                    if not any(int(e.get("id", -1)) == entry_id for e in entries):
                        self._json({"error": "vault_entry_not_found"}, status=404)
                        return
                    entries[:] = [e for e in entries if int(e.get("id", -1)) != entry_id]
                self._json({"ok": True})
                return
            match = re.fullmatch(r"/api/vault/bot-keys/(\d+)", path)
            if match:
                if not self._require_admin():
                    return
                key_id = int(match.group(1))
                with lock:
                    found = False
                    bot_id = ""
                    for item in state["vault"]["bot_keys"]:
                        if int(item.get("id", -1)) == key_id:
                            found = True
                            bot_id = str(item.get("bot_id") or "")
                            item["revoked_at"] = _utc_iso(datetime.now(timezone.utc))
                    if not found:
                        self._json({"error": "vault_bot_key_not_found"}, status=404)
                        return
                    for lease in state["vault"]["leases"]:
                        if str(lease.get("bot_id") or "") == bot_id and not lease.get("redeemed_at") and not lease.get("revoked_at"):
                            lease["revoked_at"] = _utc_iso(datetime.now(timezone.utc))
                self._json({"ok": True})
                return
            self._json({"error": "not_found"}, status=404)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            query = parse_qs(parsed.query)
            if path == "/":
                reset_state()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(dashboard_bytes)))
                self.end_headers()
                self.wfile.write(dashboard_bytes)
                return
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if path == "/manifest.webmanifest":
                body = json.dumps({"name": "Dashboard", "start_url": "/", "display": "standalone"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/manifest+json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/sw.js":
                body = b"self.addEventListener('install', () => self.skipWaiting());\nself.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));\n"
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/icon.svg":
                body = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"></svg>'
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/__test_state":
                with lock:
                    payload = {
                        "payloads": copy.deepcopy(state["payloads"]),
                        "approvals": copy.deepcopy(state["approvals"]),
                        "vault": copy.deepcopy(state["vault"]),
                        "requests": copy.deepcopy(state["requests"]),
                    }
                self._json(payload)
                return
            if path.startswith("/api/"):
                self._record("GET", path, None)
            if path == "/api/auth/session":
                body = json.dumps({"ok": True, "authenticated": True, "auth_required": False,
                                   "via": "open", "expires_in": None}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                try:
                    self.wfile.write(b": ok\n\n")
                    self.wfile.flush()
                    while not stop_event.is_set():
                        time.sleep(0.25)
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                return
            if path == "/api/vault/admin-key/status":
                with lock:
                    src = state["admin_key_source"]
                    hub_ready = state["hub_token_ready"]
                    master_state = state["master_key_state"]
                    configured = src in ("env", "db") and hub_ready and master_state == "ready"
                    can_setup = src == "none" and hub_ready and master_state == "ready"
                    can_change = src == "db" and hub_ready and master_state == "ready"
                    payload: dict[str, Any] = {
                        "ok": True,
                        "configured": configured,
                        "source": src,
                        "min_length": 16,
                        "max_length": 512,
                        "can_setup": can_setup,
                        "can_change": can_change,
                        "master_key_state": master_state,
                        "hub_token_ready": hub_ready,
                        "updated_at": None,
                    }
                    if src == "env":
                        payload["reason"] = "env_locked"
                self._json(payload)
                return
            if path == "/api/vault/status":
                self._json({"ok": True, "configured": True, "unlocked": self._has_admin_token()})
                return
            if path == "/api/vault/entries":
                if not self._require_admin():
                    return
                with lock:
                    entries = copy.deepcopy(state["vault"]["entries"])
                self._json({"ok": True, "entries": entries})
                return
            if path == "/api/vault/bot-keys":
                if not self._require_admin():
                    return
                with lock:
                    keys = copy.deepcopy(state["vault"]["bot_keys"])
                self._json({"ok": True, "keys": keys})
                return
            if path == "/api/vault/leases":
                if not self._require_admin():
                    return
                with lock:
                    leases = copy.deepcopy(state["vault"]["leases"])
                self._json({"ok": True, "leases": leases})
                return
            if path == "/api/vault/audit":
                if not self._require_admin():
                    return
                with lock:
                    audit = copy.deepcopy(state["vault"]["audit"])
                self._json({"ok": True, "audit": audit})
                return
            if path == "/api/peers":
                self._json({"peers": fixture["peers"]})
                return
            if path == "/api/shared-states":
                self._json({"states": [], "items": []})
                return
            if path == "/api/snapshot":
                with lock:
                    approvals = copy.deepcopy(state["approvals"])
                self._json(
                    {
                        "peers": fixture["peers"],
                        "recent_messages": fixture["messages"],
                        "tasks": [],
                        "approvals": approvals,
                        "rooms": [],
                        "topology_edges": [],
                    }
                )
                return
            if path == "/api/inbox":
                with lock:
                    approvals = copy.deepcopy(state["approvals"])
                decide_items = [a for a in approvals if a.get("status") in ("pending", "approved", "revised")]
                pending_count = sum(1 for a in decide_items if a.get("status") == "pending")
                self._json(
                    {
                        "decide": decide_items,
                        "unblock": [],
                        "respond": [],
                        "activity": [],
                        "counts": {
                            "decide": pending_count,
                            "unblock": 0,
                            "respond": 0,
                            "activity": 0,
                            "total_action": pending_count,
                        },
                        "generated_at": _utc_iso(datetime.now(timezone.utc)),
                    }
                )
                return
            if path == "/api/executive-overview":
                with lock:
                    approvals = copy.deepcopy(state["approvals"])
                pending = [a for a in approvals if a.get("status") == "pending"]
                now_iso = _utc_iso(datetime.now(timezone.utc))
                self._json(
                    {
                        "ok": True,
                        "window": (query.get("window") or ["7d"])[0],
                        "range_start_iso": now_iso,
                        "range_end_iso": now_iso,
                        "range_label_kst": "12/24-12/30 KST",
                        "snapshot_at": now_iso,
                        "prior_comparison_available": False,
                        "kpis": {
                            "orgs": {"total": 0, "active": 0, "paused": 0, "has_unassigned_bots": True},
                            "businesses": {"total": 0, "on_track": 0, "warning": 0, "unmeasured": 0, "unclassified_count": 0},
                            "tasks": {"open": 0, "in_progress": 0, "review": 0, "queued": 0, "overdue": 0, "done_total": 0, "done_in_window": 0, "completion_rate_pct": None},
                            "ceo_decisions": {"total": len(pending), "approvals_pending": len(pending), "questions_open": 0, "org_problems": 0, "operational_alerts": 0},
                            "bots": {"online": 1, "total": 1, "offline": 0, "working_now": 0, "waiting_now": 0, "idle_now": 1},
                            "queues": {"human_unread_total": 0, "human_action_total": 0, "bot_delivery_total": 0, "bot_online_stuck_total": 0, "orphan_total": 0},
                        },
                        "orgs": [],
                        "businesses": [],
                        "financial_summary": {"revenue_cost_profit": {"status": "unlinked"}, "customer_funnel": {"status": "by_goal_measure", "count": 0}},
                        "operations": {
                            "snapshot": {"at": now_iso, "working_now_bots": 0, "waiting_now_bots": 0, "idle_now_bots": 1, "offline_bots": 0, "human_unread_total": 0, "bot_delivery_total": 0, "bot_online_stuck_total": 0, "orphan_total": 0, "next_schedules_count": 0, "company_mode": "off", "missing_reviews_count": 0, "missing_measures_count": 0, "open_incidents_count": 0},
                            "last_24h": {"window_hours": 24, "delayed_or_failed_count": 0, "adapter_error_count": 0, "delivery_rate_pct": None, "delivery_total_24h": 0, "delivery_delivered_24h": 0, "company_tokens_7d": 0, "company_tokens_budget_7d": 0, "cost_budget": {"status": "unmeasured"}, "verified_cycles_7d": {"completed": 0, "total": 0}},
                        },
                        "matrix": {"businesses": [], "rows": [], "unlinked_summary": {"missing_business_count": 0, "missing_org_count": 0, "missing_both_count": 0, "total_unlinked_active": 0}, "unlinked_tasks_count": 0},
                        "decisions": [
                            {
                                "id": f"approval:{a['id']}",
                                "source_kind": "approval",
                                "source_id": a["id"],
                                "category": "approval",
                                "category_label": "승인 대기",
                                "title": a.get("title", ""),
                                "detail": a.get("summary", ""),
                                "due_at": None,
                                "room_id": None,
                                "task_id": None,
                                "bot_id": a.get("requester_id"),
                                "unit_id": None,
                                "action_label": "승인 검토",
                                "action_target": f"/api/approvals/{a['id']}",
                            }
                            for a in pending
                        ],
                        "activity_time": {
                            "window": "7d",
                            "range_start_iso": now_iso,
                            "range_end_iso": now_iso,
                            "range_label_kst": "12/24-12/30 KST",
                            "has_history": False,
                            "coverage_pct": 0,
                            "utilization_pct": None,
                            "idle_pct": None,
                            "working_hours": 0,
                            "waiting_hours": 0,
                            "idle_hours": 0,
                            "offline_hours": 0,
                            "unknown_hours": 0,
                            "prior_comparison_available": False,
                            "prior_period": {"available": False, "coverage_pct": 0, "utilization_pct": None, "idle_pct": None, "delta_utilization_pp": None},
                            "by_org": [],
                            "by_bot": [],
                            "long_idle_bots": [],
                        },
                    }
                )
                return
            if path == "/api/executive-overview/decisions":
                now_iso = _utc_iso(datetime.now(timezone.utc))
                self._json(
                    {
                        "ok": True,
                        "snapshot_at_iso": now_iso,
                        "status": (query.get("status") or ["open"])[0],
                        "lane": (query.get("lane") or ["all"])[0],
                        "kind": (query.get("kind") or ["all"])[0],
                        "total": 0,
                        "ceo_decision_total": 0,
                        "ops_issue_total": 0,
                        "filtered_total": 0,
                        "counts_by_kind": {},
                        "flags_summary": {},
                        "limit": 25,
                        "offset": 0,
                        "has_more": False,
                        "items": [],
                    }
                )
                return
            if path == "/api/messages":
                room = (query.get("room_id") or [""])[0]
                rows = [m for m in fixture["messages"] if not room or m.get("room_id") == room]
                rows = sorted(rows, key=lambda m: int(m["id"]), reverse=True)
                self._json({"messages": rows, "has_more": False, "next_before_id": None})
                return
            self._json({"error": "not_found"}, status=404)

    return GatewayHandler


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        return


# ---------------------------------------------------------------------------
# Page-side scenario helpers (inside the real dashboard closure via __vaultTest)
# ---------------------------------------------------------------------------

_PREAMBLE_JS = r"""
const $id = id => document.getElementById(id);
const q = sel => document.querySelector(sel);
const qa = sel => Array.from(document.querySelectorAll(sel));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const $V = window.__vaultTest;
async function waitUntil(desc, fn, timeout = 12000) {
 const end = Date.now() + timeout;
 let lastErr = null;
 while (Date.now() < end) {
  try {
   const value = await fn();
   if (value) return value;
  } catch (err) { lastErr = err; }
  await sleep(50);
 }
 throw new Error('Timed out waiting for ' + desc + (lastErr ? ': ' + lastErr.message : ''));
}
async function testState() {
 const res = await fetch('/__test_state', { cache: 'no-store' });
 return await res.json();
}
function setValue(input, value) {
 input.focus();
 input.value = value;
 input.dispatchEvent(new Event('input', { bubbles: true }));
 input.dispatchEvent(new Event('change', { bubbles: true }));
}
function storageSnapshot() {
 const out = {};
 for (const [name, store] of [['local', localStorage], ['session', sessionStorage]]) {
  const entries = {};
  for (let i = 0; i < store.length; i++) {
   const key = store.key(i);
   entries[key] = store.getItem(key);
  }
  out[name] = entries;
 }
 return out;
}
function storageContains(needle) {
 const all = storageSnapshot();
 for (const store of Object.values(all)) {
  for (const value of Object.values(store)) {
   if (String(value || '').includes(needle)) return true;
  }
 }
 return false;
}
async function clickVaultTrigger() {
 await waitUntil('vault trigger button', () => !!$id('secretVaultBtn'));
 $id('secretVaultBtn').click();
 await waitUntil('vault dialog locked', () => {
  const dlg = $id('secretVaultDialog');
  return !!dlg && dlg.open && !$id('secretVaultLocked').hidden && $id('secretVaultBody').hidden;
 });
}
async function unlockVaultModal(adminKey) {
 setValue($id('vaultDialogAdminKey'), adminKey);
 $id('vaultDialogUnlockBtn').click();
 await waitUntil('vault unlocked body', () => {
  const dlg = $id('secretVaultDialog');
  return !!dlg && dlg.open && !$id('secretVaultBody').hidden && !!q('#vaultPanelEntries .sv-entry-card');
 });
}
"""

_SCENARIO_VAULT_LOCK_UNLOCK = _PREAMBLE_JS + r"""
const triggerPresent = !!$id('secretVaultBtn');
const storageBefore = storageSnapshot();
await clickVaultTrigger();
const dlg = $id('secretVaultDialog');
const lockedState = {
 open: dlg.open,
 lockedVisible: !$id('secretVaultLocked').hidden,
 bodyHidden: $id('secretVaultBody').hidden,
 setupHidden: $id('secretVaultSetup').hidden,
 badge: $id('secretVaultStateBadge').textContent,
 adminInputType: $id('vaultDialogAdminKey').type,
 hasUnlockForm: !!$id('vaultDialogUnlockForm'),
};
await unlockVaultModal('admin-key-secret');
const entryCard = q('#vaultPanelEntries .sv-entry-card[data-entry-name="openai_api_key"]');
const unlockedState = {
 bodyVisible: !$id('secretVaultBody').hidden,
 lockedHidden: $id('secretVaultLocked').hidden,
 badge: $id('secretVaultStateBadge').textContent,
 token: $V.getToken(),
 keyInputCleared: $id('vaultDialogAdminKey').value === '',
 entries: qa('#vaultPanelEntries .sv-entry-card').map(c => c.dataset.entryName),
 hintText: entryCard ? (entryCard.querySelector('.sv-hint')?.textContent || '') : '',
 plaintextInDom: document.body.innerHTML.includes('PLAINTEXT-OPENAI-DO-NOT-LEAK'),
 plaintextInText: document.body.textContent.includes('PLAINTEXT-OPENAI-DO-NOT-LEAK'),
 tabsPresent: ['vaultTabEntries', 'vaultTabBotKeys', 'vaultTabLeases', 'vaultTabAudit'].map(id => !!$id(id)),
 activeTab: q('.sv-tab[aria-selected="true"]')?.id || '',
 storageWithToken: storageContains('vault-admin-session-token-777'),
 storageWithAdminKey: storageContains('admin-key-secret'),
 storageWithPlaintext: storageContains('PLAINTEXT-OPENAI-DO-NOT-LEAK'),
};

$id('vaultTabBotKeys').click();
await waitUntil('bot keys panel', () => !$id('vaultPanelBotKeys').hidden && !!q('#vaultPanelBotKeys .sv-botkey-card'));
const botKeysBefore = qa('#vaultPanelBotKeys .sv-botkey-card').map(c => c.dataset.keyId);
setValue($id('vaultBotKeyBotId'), 'bot');
setValue($id('vaultBotKeyLabel'), '배포 봇 키');
$id('vaultBotKeyIssueBtn').click();
await waitUntil('key reveal dialog', () => $id('vaultKeyRevealDialog').open && $id('vaultKeyRevealValue').value.startsWith('vbt_'));
const rawKey = $id('vaultKeyRevealValue').value;
const revealInputType = $id('vaultKeyRevealValue').type;
window.__copied = null;
try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async value => { window.__copied = value; } } }); } catch {}
$id('vaultKeyRevealCopyBtn').click();
await waitUntil('copied raw key', () => window.__copied === rawKey);
const copyBtnText = $id('vaultKeyRevealCopyBtn').textContent;
$id('vaultKeyRevealCloseBtn').click();
await waitUntil('reveal dialog closed and cleared', () => !$id('vaultKeyRevealDialog').open && $id('vaultKeyRevealValue').value === '');
await waitUntil('new bot key card', () => qa('#vaultPanelBotKeys .sv-botkey-card').some(c => c.dataset.keyId === '2'));
const botKeysAfter = qa('#vaultPanelBotKeys .sv-botkey-card').map(c => c.dataset.keyId);
const botKeyNewText = q('#vaultPanelBotKeys .sv-botkey-card[data-key-id="2"]')?.textContent || '';
const rawKeyInDomAfterClose = document.body.innerHTML.includes(rawKey) || document.body.textContent.includes(rawKey);
const newKeyCard = q('#vaultPanelBotKeys .sv-botkey-card[data-key-id="2"]');
newKeyCard.querySelector('.sv-key-revoke').click();
await waitUntil('bot key revoked', () => {
 const c = q('#vaultPanelBotKeys .sv-botkey-card[data-key-id="2"]');
 return !!c && !!c.querySelector('.sv-status-badge.is-revoked');
});
const botKeyRevoked = !!q('#vaultPanelBotKeys .sv-botkey-card[data-key-id="2"] .sv-status-badge.is-revoked');

$id('vaultTabLeases').click();
await waitUntil('lease card rendered', () => !$id('vaultPanelLeases').hidden && !!q('#vaultPanelLeases .sv-lease-card[data-lease-id="1"]'));
const leaseCardBefore = q('#vaultPanelLeases .sv-lease-card[data-lease-id="1"]');
const leaseBefore = {
 status: leaseCardBefore.dataset.leaseStatus,
 hasRevoke: !!leaseCardBefore.querySelector('.sv-lease-revoke'),
 text: leaseCardBefore.textContent,
};
leaseCardBefore.querySelector('.sv-lease-revoke').click();
await waitUntil('lease revoked', () => q('#vaultPanelLeases .sv-lease-card[data-lease-id="1"]')?.dataset.leaseStatus === 'revoked');
const leaseCardAfter = q('#vaultPanelLeases .sv-lease-card[data-lease-id="1"]');
const leaseAfter = {
 status: leaseCardAfter.dataset.leaseStatus,
 hasRevoke: !!leaseCardAfter.querySelector('.sv-lease-revoke'),
 text: leaseCardAfter.textContent,
};

$id('vaultTabAudit').click();
await waitUntil('audit rendered', () => !$id('vaultPanelAudit').hidden && !!q('#vaultPanelAudit .sv-audit-card'));
const audit = {
 count: qa('#vaultPanelAudit .sv-audit-card').length,
 text: q('#vaultPanelAudit .sv-audit-card').textContent,
};

return {
 triggerPresent,
 storageBefore,
 lockedState,
 unlockedState,
 botKeysBefore,
 rawKey,
 revealInputType,
 copiedRawKey: window.__copied,
 copyBtnText,
 botKeysAfter,
 botKeyNewText,
 rawKeyInDomAfterClose,
 botKeyRevoked,
 leaseBefore,
 leaseAfter,
 audit,
};
"""

_SCENARIO_ENTRY_CRUD = _PREAMBLE_JS + r"""
await clickVaultTrigger();
await unlockVaultModal('admin-key-secret');
const secretInput = $id('vaultEntryValue');
const secretInputTypeBefore = secretInput.type;
setValue($id('vaultEntryName'), 'new_api_key');
setValue($id('vaultEntryLabel'), 'New API Key');
setValue($id('vaultEntryKind'), 'api_key');
setValue($id('vaultEntryServiceHint'), 'api.example.com');
setValue($id('vaultEntryInjectHeader'), 'Authorization');
setValue($id('vaultEntryInjectPrefix'), 'Bearer ');
setValue($id('vaultEntryUsername'), 'svc-user');
const botCheck = q('#vaultEntryAllowedBots input[value="bot"]');
if (botCheck && !botCheck.checked) botCheck.click();
const proxyCheck = $id('vaultEntryAllowProxy');
if (proxyCheck && !proxyCheck.checked) proxyCheck.click();
const leaseCheck = $id('vaultEntryAllowLease');
if (leaseCheck && !leaseCheck.checked) leaseCheck.click();
setValue($id('vaultEntryValue'), 'sk-super-secret-value-9999');
$id('vaultEntrySubmitBtn').click();
await waitUntil('new entry card rendered', () => !!q('.sv-entry-card[data-entry-name="new_api_key"]'));
const createdCard = q('.sv-entry-card[data-entry-name="new_api_key"]');
const afterCreate = {
 nameInputCleared: ($id('vaultEntryValue') || {}).value === '',
 plaintextInDom: document.body.innerHTML.includes('sk-super-secret-value-9999') || document.body.textContent.includes('sk-super-secret-value-9999'),
 plaintextInStorage: storageContains('sk-super-secret-value-9999'),
 hint: createdCard.querySelector('.sv-hint')?.textContent || '',
 cardText: createdCard.textContent,
};

createdCard.querySelector('.sv-entry-edit').click();
await waitUntil('edit form active', () => $id('vaultEntryName').readOnly && $id('vaultEntryName').value === 'new_api_key');
const editState = {
 nameReadOnly: $id('vaultEntryName').readOnly,
 cancelButtonPresent: !!$id('vaultEntryCancelEditBtn'),
};
setValue($id('vaultEntryValue'), 'sk-rotated-secret-7777');
$id('vaultEntrySubmitBtn').click();
await waitUntil('rotated hint rendered', () => (q('.sv-entry-card[data-entry-name="new_api_key"] .sv-hint')?.textContent || '').includes('7777'));
const afterRotate = {
 hint: q('.sv-entry-card[data-entry-name="new_api_key"] .sv-hint').textContent,
 inputCleared: ($id('vaultEntryValue') || {}).value === '',
 plaintextInDom: document.body.innerHTML.includes('sk-rotated-secret-7777') || document.body.textContent.includes('sk-rotated-secret-7777'),
 editCancelGone: !$id('vaultEntryCancelEditBtn'),
};

q('.sv-entry-card[data-entry-name="new_api_key"] .sv-entry-delete').click();
await waitUntil('entry deleted from dom', () => !q('.sv-entry-card[data-entry-name="new_api_key"]'));
const afterDelete = {
 exists: !!q('.sv-entry-card[data-entry-name="new_api_key"]'),
 remaining: qa('#vaultPanelEntries .sv-entry-card').map(c => c.dataset.entryName),
};

return { secretInputTypeBefore, afterCreate, editState, afterRotate, afterDelete };
"""

_SCENARIO_ENTRY_DEFAULT_FORM = _PREAMBLE_JS + r"""
await clickVaultTrigger();
await unlockVaultModal('admin-key-secret');
const formHeaderBlank = ($id('vaultEntryInjectHeader') || {}).value === '';
const kindPlaceholder = ($id('vaultEntryKind') || {}).placeholder || '';
setValue($id('vaultEntryName'), 'default_header_key');
setValue($id('vaultEntryValue'), 'sk-default-header-value-1111');
$id('vaultEntrySubmitBtn').click();
await waitUntil('default entry card rendered', () => !!q('.sv-entry-card[data-entry-name="default_header_key"]'));
const card = q('.sv-entry-card[data-entry-name="default_header_key"]');
return {
 formHeaderBlank,
 kindPlaceholder,
 cardText: card.textContent,
 formError: ($id('vaultEntryFormError') || {}).textContent || '',
};
"""

_SCENARIO_SECRET_FIELD_APPROVAL = _PREAMBLE_JS + r"""
$V.openMessengerRoom('direct:bot');
const log = $id('ktmLog');
await waitUntil('secret approval form 501', () => !!log.querySelector('.approval-form-card[data-approval-id="501"]'));
const form = log.querySelector('.approval-form-card[data-approval-id="501"]');
const field = form.querySelector('.ap-form-field[data-field-id="api_key"]');
const secretInput = field.querySelector('input.ap-secret-input');
const eye = field.querySelector('.ap-secret-single-row .ap-secret-eye');
const target = field.querySelector('.ap-secret-target');
const approval501 = $V.displayed.approvals.find(a => Number(a.id) === 501);
const before = {
 inputType: secretInput.type,
 eyePressed: eye.getAttribute('aria-pressed'),
 targetVaultName: target?.dataset.vaultName || '',
 targetLabel: target?.querySelector('.ap-secret-target-label')?.textContent || '',
 targetName: target?.querySelector('.ap-secret-target-name')?.textContent || '',
 requiresAdmin: $V.approvalRequiresVaultAdmin(approval501),
 tokenBefore: $V.getToken(),
};
eye.click();
const afterEyeShow = { inputType: secretInput.type, eyePressed: eye.getAttribute('aria-pressed') };
eye.click();
const afterEyeHide = { inputType: secretInput.type, eyePressed: eye.getAttribute('aria-pressed') };
setValue(secretInput, 'sk-chat-secret-PLAINTEXT-42');
const plainBefore = {
 inChatText: log.textContent.includes('sk-chat-secret-PLAINTEXT-42'),
 inChatHtml: log.innerHTML.includes('sk-chat-secret-PLAINTEXT-42'),
 inStorage: storageContains('sk-chat-secret-PLAINTEXT-42'),
};
form.querySelector('.ap-form-submit').click();
await waitUntil('inline vault unlock dialog', () => $id('vaultUnlockDialog').open);
const unlockState = {
 dialogOpen: $id('vaultUnlockDialog').open,
 mainVaultOpen: $id('secretVaultDialog').open,
 keyInputType: $id('vaultUnlockAdminKey').type,
 tokenWhileLocked: $V.getToken(),
};
await sleep(80);
const beforeUnlockState = await testState();
const noDecideBeforeUnlock = beforeUnlockState.payloads.length === 0
 && beforeUnlockState.requests.filter(r => r.method === 'POST' && r.path === '/api/approvals/501/decide').length === 0;
setValue($id('vaultUnlockAdminKey'), 'admin-key-secret');
$id('vaultUnlockSubmitBtn').click();
await waitUntil('secret approval decide payload', async () => {
 const s = await testState();
 return s.payloads.some(p => p.approval_id === 501);
});
await waitUntil('approved secret summary rendered', () => {
 const card = log.querySelector('.kt-approval-card[data-approval-id="501"]');
 return !!card && !!card.querySelector('.ap-answers-summary') && !card.querySelector('.approval-form-card');
});
const approvedCard = log.querySelector('.kt-approval-card[data-approval-id="501"]');
const summaryText = approvedCard.querySelector('.ap-answers-summary')?.textContent || '';
const after = {
 token: $V.getToken(),
 unlockDialogClosed: !$id('vaultUnlockDialog').open,
 summaryText,
 summaryContainsVaultRef: summaryText.includes('vault://openai_api_key'),
 summaryContainsPlaintext: summaryText.includes('sk-chat-secret-PLAINTEXT-42'),
 chatHasPlaintext: log.textContent.includes('sk-chat-secret-PLAINTEXT-42') || log.innerHTML.includes('sk-chat-secret-PLAINTEXT-42'),
 storageHasPlaintext: storageContains('sk-chat-secret-PLAINTEXT-42'),
 storageHasToken: storageContains('vault-admin-session-token-777'),
 storageHasAdminKey: storageContains('admin-key-secret'),
};

const probe = $V.renderApprovalCard({
 id: 950, status: 'pending', title: 'probe', requester_id: 'bot',
 fields: [{ id: 'p', label: 'Probe', type: 'secret', required: true }],
}, 'chat');
const probeInput = probe.querySelector('input.ap-secret-input');
probeInput.value = 'sk-probe-plaintext';
$V.clearApprovalSecretInputs(probe);
const clearProbe = probeInput.value === '';

return { before, afterEyeShow, afterEyeHide, plainBefore, unlockState, noDecideBeforeUnlock, after, clearProbe };
"""

_SCENARIO_VAULT_LEASE_APPROVAL = _PREAMBLE_JS + r"""
$V.openMessengerRoom('direct:bot');
const log = $id('ktmLog');
await waitUntil('lease approval card 502', () => !!log.querySelector('.kt-approval-card[data-approval-id="502"]'));
const card = log.querySelector('.kt-approval-card[data-approval-id="502"]');
const banner = card.querySelector('.ap-vault-lease');
const approval502 = $V.displayed.approvals.find(a => Number(a.id) === 502);
const before = {
 hasBanner: !!banner,
 bannerText: banner ? banner.textContent : '',
 entryName: banner?.dataset.entryName || '',
 botId: banner?.dataset.botId || '',
 ttlSeconds: banner?.dataset.ttlSeconds || '',
 hasUntrustedLabel: (banner?.textContent || '').includes('봇 요청 사유 (미검증)'),
 hasReason: (banner?.textContent || '').includes('배포 스크립트에서 API 키 필요'),
 requiresAdmin: $V.approvalRequiresVaultAdmin(approval502),
 tokenBefore: $V.getToken(),
};
const approveBtn = card.querySelector('.kt-approval-approve');
approveBtn.click();
await waitUntil('lease inline unlock dialog', () => $id('vaultUnlockDialog').open);
await sleep(80);
const beforeUnlockState = await testState();
const noDecideBeforeUnlock = beforeUnlockState.payloads.length === 0
 && beforeUnlockState.requests.filter(r => r.method === 'POST' && r.path === '/api/approvals/502/decide').length === 0;
setValue($id('vaultUnlockAdminKey'), 'admin-key-secret');
$id('vaultUnlockSubmitBtn').click();
await waitUntil('lease approval decide payload', async () => {
 const s = await testState();
 return s.payloads.some(p => p.approval_id === 502);
});
await waitUntil('lease approval resolved', () => {
 const c = log.querySelector('.kt-approval-card[data-approval-id="502"]');
 return !!c && !c.querySelector('.kt-approval-approve');
});
return {
 before,
 noDecideBeforeUnlock,
 token: $V.getToken(),
 storageHasToken: storageContains('vault-admin-session-token-777'),
};
"""

_SCENARIO_SECRET_REJECT_APPROVAL = _PREAMBLE_JS + r"""
$V.openMessengerRoom('direct:bot');
const log = $id('ktmLog');
await waitUntil('secret approval form 501', () => !!log.querySelector('.approval-form-card[data-approval-id="501"]'));
const form = log.querySelector('.approval-form-card[data-approval-id="501"]');
const tokenBefore = $V.getToken();
form.querySelector('.kt-approval-reject').click();
await waitUntil('secret reject inline unlock dialog', () => $id('vaultUnlockDialog').open);
await sleep(80);
const lockedState = await testState();
const noDecideBeforeUnlock = lockedState.payloads.length === 0
 && lockedState.requests.filter(r => r.method === 'POST' && r.path === '/api/approvals/501/decide').length === 0;
setValue($id('vaultUnlockAdminKey'), 'admin-key-secret');
$id('vaultUnlockSubmitBtn').click();
await waitUntil('secret reject decide payload', async () => {
 const st = await testState();
 return st.payloads.some(p => p.approval_id === 501 && p.payload.decision === 'rejected');
});
const finalState = await testState();
return {
 tokenBefore,
 noDecideBeforeUnlock,
 unlockDialogClosed: !$id('vaultUnlockDialog').open,
 token: $V.getToken(),
 payload: finalState.payloads.find(p => p.approval_id === 501),
 storageHasToken: storageContains('vault-admin-session-token-777'),
};
"""

_SCENARIO_VAULT_LEASE_REJECT_APPROVAL = _PREAMBLE_JS + r"""
$V.openMessengerRoom('direct:bot');
const log = $id('ktmLog');
await waitUntil('lease approval card 502', () => !!log.querySelector('.kt-approval-card[data-approval-id="502"]'));
const card = log.querySelector('.kt-approval-card[data-approval-id="502"]');
const tokenBefore = $V.getToken();
card.querySelector('.kt-approval-reject').click();
await waitUntil('lease reject inline unlock dialog', () => $id('vaultUnlockDialog').open);
await sleep(80);
const lockedState = await testState();
const noDecideBeforeUnlock = lockedState.payloads.length === 0
 && lockedState.requests.filter(r => r.method === 'POST' && r.path === '/api/approvals/502/decide').length === 0;
setValue($id('vaultUnlockAdminKey'), 'admin-key-secret');
$id('vaultUnlockSubmitBtn').click();
await waitUntil('lease reject decide payload', async () => {
 const st = await testState();
 return st.payloads.some(p => p.approval_id === 502 && p.payload.decision === 'rejected');
});
const finalState = await testState();
return {
 tokenBefore,
 noDecideBeforeUnlock,
 unlockDialogClosed: !$id('vaultUnlockDialog').open,
 token: $V.getToken(),
 payload: finalState.payloads.find(p => p.approval_id === 502),
 storageHasToken: storageContains('vault-admin-session-token-777'),
};
"""

_SCENARIO_RESPONSIVE = _PREAMBLE_JS + r"""
await clickVaultTrigger();
await unlockVaultModal('admin-key-secret');
const dlg = $id('secretVaultDialog');
const rect = dlg.getBoundingClientRect();
const triggerRect = $id('secretVaultBtn').getBoundingClientRect();
const grid = q('#vaultEntryForm .sv-form-grid');
const columns = grid ? getComputedStyle(grid).gridTemplateColumns.split(' ').filter(Boolean).length : 0;
return {
 viewport: { w: window.innerWidth, h: window.innerHeight },
 dlgRect: { left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom, width: rect.width, height: rect.height },
 dlgOverflowX: dlg.scrollWidth - dlg.clientWidth,
 bodyOverflowX: $id('secretVaultBody').scrollWidth - $id('secretVaultBody').clientWidth,
 entriesPanelOverflowX: $id('vaultPanelEntries').scrollWidth - $id('vaultPanelEntries').clientWidth,
 docOverflowX: document.documentElement.scrollWidth - window.innerWidth,
 trigger: { left: triggerRect.left, right: triggerRect.right, width: triggerRect.width, height: triggerRect.height, visible: triggerRect.width > 0 && triggerRect.height > 0 },
 tabsVisible: qa('.sv-tab').filter(t => t.getBoundingClientRect().width > 0).length,
 formColumns: columns,
};
"""

_SCENARIO_ADMIN_KEY_SETUP = _PREAMBLE_JS + r"""
await fetch('/__test_mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source: 'none', hub_token_ready: true, master_key_state: 'ready' }) });
$id('secretVaultBtn').click();
await waitUntil('setup mode shown', () => $id('secretVaultDialog').open && !$id('secretVaultSetup').hidden && !$id('vaultSetupForm').hidden);
setValue($id('vaultSetupAdminKey'), 'short');
setValue($id('vaultSetupAdminKeyConfirm'), 'short');
$id('vaultSetupSubmitBtn').click();
await waitUntil('short error shown', () => !$id('vaultSetupError').hidden && $id('vaultSetupError').textContent.includes('16'));
const shortErr = $id('vaultSetupError').textContent;
const shortCleared = $id('vaultSetupAdminKey').value === '' && $id('vaultSetupAdminKeyConfirm').value === '';

setValue($id('vaultSetupAdminKey'), 'setup-admin-key-1234567890');
setValue($id('vaultSetupAdminKeyConfirm'), 'mismatch-admin-key-1234567');
$id('vaultSetupSubmitBtn').click();
await waitUntil('mismatch error shown', () => !$id('vaultSetupError').hidden && $id('vaultSetupError').textContent.includes('일치'));
const mismatchErr = $id('vaultSetupError').textContent;

setValue($id('vaultSetupAdminKey'), 'setup-admin-key-1234567890');
setValue($id('vaultSetupAdminKeyConfirm'), 'setup-admin-key-1234567890');
$id('vaultSetupSubmitBtn').click();
await waitUntil('vault opened after setup', () => !$id('secretVaultBody').hidden && !!q('#vaultPanelEntries .sv-entry-card'));
return {
 shortErr,
 shortCleared,
 mismatchErr,
 token: $V.getToken(),
 inputsCleared: $id('vaultSetupAdminKey').value === '' && $id('vaultSetupAdminKeyConfirm').value === '',
 storageLeaked: storageContains('setup-admin-key-1234567890'),
};
"""

_SCENARIO_ADMIN_KEY_INLINE_UNLOCK_SETUP = _PREAMBLE_JS + r"""
await fetch('/__test_mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source: 'none', hub_token_ready: true, master_key_state: 'ready' }) });
$V.openMessengerRoom('direct:bot');
const log = $id('ktmLog');
await waitUntil('secret approval form 501', () => !!log.querySelector('.approval-form-card[data-approval-id="501"]'));
const form = log.querySelector('.approval-form-card[data-approval-id="501"]');
setValue(form.querySelector('input.ap-secret-input'), 'sk-inline-setup-secret-42');
form.querySelector('.ap-form-submit').click();
await waitUntil('inline setup form shown', () => $id('vaultUnlockDialog').open && !$id('vaultUnlockSetupForm').hidden && $id('vaultUnlockForm').hidden);
setValue($id('vaultUnlockNewAdminKey'), 'inline-setup-key-1234567890');
setValue($id('vaultUnlockConfirmAdminKey'), 'inline-setup-key-1234567890');
$id('vaultUnlockSetupSubmitBtn').click();
await waitUntil('approval 501 decided after inline setup', async () => {
 const s = await testState();
 return s.payloads.some(p => p.approval_id === 501);
});
const st = await testState();
const payload = st.payloads.find(p => p.approval_id === 501);
return {
 dialogClosed: !$id('vaultUnlockDialog').open,
 inputsCleared: $id('vaultUnlockNewAdminKey').value === '' && $id('vaultUnlockConfirmAdminKey').value === '',
 token: $V.getToken(),
 decided: !!payload,
 decideHeaderMatchesToken: !!(payload && payload.headers['x-vault-admin-token'] === $V.getToken()),
};
"""

_SCENARIO_ADMIN_KEY_CHANGE = _PREAMBLE_JS + r"""
await fetch('/__test_mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source: 'db', admin_key_value: 'db-initial-admin-key-1234' }) });
await clickVaultTrigger();
await unlockVaultModal('db-initial-admin-key-1234');
const oldToken = $V.getToken();
const details = $id('vaultBodyAdminKeyDetails');
details.open = true;
await waitUntil('change form rendered', () => !!$id('vaultBodyAdminKeyChangeForm'));
setValue($id('vaultBodyCurrentAdminKey'), 'wrong-current-key-123456');
setValue($id('vaultBodyNewAdminKey'), 'db-rotated-admin-key-5678');
setValue($id('vaultBodyConfirmAdminKey'), 'db-rotated-admin-key-5678');
$id('vaultBodyAdminKeyChangeSubmitBtn').click();
await waitUntil('wrong current error', () => !$id('vaultBodyAdminKeyChangeError').hidden);
const wrongErr = $id('vaultBodyAdminKeyChangeError').textContent;
setValue($id('vaultBodyCurrentAdminKey'), 'db-initial-admin-key-1234');
setValue($id('vaultBodyNewAdminKey'), 'db-rotated-admin-key-5678');
setValue($id('vaultBodyConfirmAdminKey'), 'db-rotated-admin-key-5678');
$id('vaultBodyAdminKeyChangeSubmitBtn').click();
await waitUntil('token rotated', () => $V.getToken() && $V.getToken() !== oldToken && !$id('vaultBodyAdminKeyDetails').open && !$id('secretVaultBody').hidden);
return {
 wrongErr,
 oldToken,
 newToken: $V.getToken(),
 detailsClosed: !$id('vaultBodyAdminKeyDetails').open,
 bodyVisible: !$id('secretVaultBody').hidden,
 inputsCleared: ($id('vaultBodyCurrentAdminKey')?.value || '') === '' && ($id('vaultBodyNewAdminKey')?.value || '') === '' && ($id('vaultBodyConfirmAdminKey')?.value || '') === '',
};
"""

_SCENARIO_ADMIN_KEY_ENV_LOCKED = _PREAMBLE_JS + r"""
await clickVaultTrigger();
const details = $id('vaultLockedAdminKeyDetails');
details.open = true;
await waitUntil('env lock notice rendered', () => !!q('#vaultLockedAdminKeyBox .sv-env-lock-notice'));
const noticeText = q('#vaultLockedAdminKeyBox .sv-env-lock-notice').textContent;
const hasChangeForm = !!$id('vaultLockedAdminKeyChangeForm');
return { noticeText, hasChangeForm };
"""

_SCENARIO_ADMIN_KEY_BLOCKED = _PREAMBLE_JS + r"""
await fetch('/__test_mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source: 'none', master_key_state: 'mismatch' }) });
$id('secretVaultBtn').click();
await waitUntil('blocked banner shown', () => $id('secretVaultDialog').open && !$id('secretVaultSetup').hidden && !$id('secretVaultSetupBlocked').hidden && $id('vaultSetupForm').hidden);
return {
 blockedText: $id('secretVaultSetupBlocked').textContent,
 formHidden: $id('vaultSetupForm').hidden,
};
"""

_SCENARIOS = [
    {"name": "vault_lock_unlock_tabs", "expr": _SCENARIO_VAULT_LOCK_UNLOCK},
    {"name": "vault_entry_create_rotate_delete", "expr": _SCENARIO_ENTRY_CRUD},
    {"name": "vault_entry_default_form", "expr": _SCENARIO_ENTRY_DEFAULT_FORM},
    {"name": "secret_field_approval", "expr": _SCENARIO_SECRET_FIELD_APPROVAL},
    {"name": "vault_lease_approval", "expr": _SCENARIO_VAULT_LEASE_APPROVAL},
    {"name": "secret_reject_approval", "expr": _SCENARIO_SECRET_REJECT_APPROVAL},
    {"name": "vault_lease_reject_approval", "expr": _SCENARIO_VAULT_LEASE_REJECT_APPROVAL},
    {"name": "responsive_390", "expr": _SCENARIO_RESPONSIVE, "viewport": {"width": 390, "height": 844, "mobile": True}},
    {"name": "responsive_1280", "expr": _SCENARIO_RESPONSIVE, "viewport": {"width": 1280, "height": 900, "mobile": False}},
    {"name": "admin_key_setup_dialog", "expr": _SCENARIO_ADMIN_KEY_SETUP},
    {"name": "admin_key_inline_unlock_setup", "expr": _SCENARIO_ADMIN_KEY_INLINE_UNLOCK_SETUP},
    {"name": "admin_key_change_flow", "expr": _SCENARIO_ADMIN_KEY_CHANGE},
    {"name": "admin_key_env_locked_notice", "expr": _SCENARIO_ADMIN_KEY_ENV_LOCKED},
    {"name": "admin_key_blocked_banner", "expr": _SCENARIO_ADMIN_KEY_BLOCKED},
]

_HARNESS_JS = r"""
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');

const chromeBin = process.argv[2];
const baseUrl = process.argv[3];
const scenarios = JSON.parse(process.argv[4]);

function launchChrome(userDataDir) {
  return new Promise((resolve, reject) => {
    const args = [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--remote-debugging-port=0',
      `--user-data-dir=${userDataDir}`,
      'about:blank',
    ];
    const env = { ...process.env };
    if (process.platform === 'linux') {
      args.push('--no-sandbox', '--disable-dev-shm-usage');
      env.DBUS_SESSION_BUS_ADDRESS = '/dev/null';
    }
    const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'], env });
    let stderr = '';
    const timer = setTimeout(() => {
      try { proc.kill('SIGKILL'); } catch {}
      reject(new Error('Chrome startup timed out. stderr=' + stderr));
    }, 45000);
    proc.stderr.on('data', chunk => {
      stderr += chunk.toString('utf8');
      const m = stderr.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) {
        clearTimeout(timer);
        resolve({ proc, wsBrowserUrl: m[1] });
      }
    });
    proc.on('exit', code => {
      clearTimeout(timer);
      reject(new Error('Chrome exited early code=' + code + ' stderr=' + stderr));
    });
  });
}

class CDP {
  constructor(ws, onEvent) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    this.onEvent = onEvent || (() => {});
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString('utf8'));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method) {
        this.onEvent(msg);
      }
    });
  }
  send(method, params = {}, sessionId = undefined) {
    const id = ++this.id;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }
}

function connectWs(url) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(url);
    ws.addEventListener('open', () => resolve(ws));
    ws.addEventListener('error', err => reject(new Error('WebSocket error: ' + err.message)));
  });
}

const BOOT_EXPR = `document.readyState === 'complete' && !!window.__vaultTest && !!document.getElementById('secretVaultBtn') && (() => { try { const d = window.__vaultTest.displayed; return !!d && Array.isArray(d.peers) && d.peers.length >= 2 && Array.isArray(d.approvals) && d.approvals.length >= 2; } catch (e) { return false; } })()`;

(async () => {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'secret-vault-cdp-'));
  let proc = null;
  try {
    const launched = await launchChrome(userDataDir);
    proc = launched.proc;
    const pageErrors = [];
    const ws = await connectWs(launched.wsBrowserUrl);
    const cdp = new CDP(ws, msg => {
      if (msg.method === 'Runtime.exceptionThrown') {
        const details = msg.params && msg.params.exceptionDetails ? msg.params.exceptionDetails : {};
        pageErrors.push('exception: ' + (details.exception && details.exception.description ? details.exception.description : details.text || 'unknown'));
      } else if (msg.method === 'Runtime.consoleAPICalled') {
        const type = msg.params && msg.params.type;
        if (type === 'error' || type === 'assert') {
          const args = (msg.params && msg.params.args) || [];
          pageErrors.push('console.' + type + ': ' + args.map(a => a.value !== undefined ? String(a.value) : (a.description || '')).join(' '));
        }
      } else if (msg.method === 'Log.entryAdded') {
        const entry = msg.params && msg.params.entry ? msg.params.entry : {};
        if (entry.level === 'error') pageErrors.push('log.' + (entry.source || '') + ': ' + (entry.text || ''));
      }
    });

    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: "try { localStorage.setItem('peers_bridge.lang', 'ko'); } catch (e) {}" }, sessionId);
    await cdp.send('Log.enable', {}, sessionId);

    const results = {};
    for (const sc of scenarios) {
      pageErrors.length = 0;
      const vp = sc.viewport || { width: 1440, height: 900, mobile: false };
      await cdp.send('Emulation.setDeviceMetricsOverride', {
        width: vp.width,
        height: vp.height,
        deviceScaleFactor: vp.mobile ? 2 : 1,
        mobile: Boolean(vp.mobile),
      }, sessionId);
      await cdp.send('Page.navigate', { url: baseUrl + '/' }, sessionId);
      let booted = false;
      for (let i = 0; i < 400; i++) {
        const ready = await cdp.send('Runtime.evaluate', { expression: BOOT_EXPR, returnByValue: true }, sessionId);
        if (ready.result && ready.result.value) { booted = true; break; }
        await new Promise(r => setTimeout(r, 50));
      }
      if (!booted) {
        const probe = await cdp.send('Runtime.evaluate', {
          expression: 'JSON.stringify({ ready: document.readyState, hasBridge: !!window.__vaultTest, trigger: !!document.getElementById("secretVaultBtn"), peers: window.__vaultTest && window.__vaultTest.displayed ? (window.__vaultTest.displayed.peers || []).length : null, approvals: window.__vaultTest && window.__vaultTest.displayed ? (window.__vaultTest.displayed.approvals || []).length : null, errors: ' + JSON.stringify(pageErrors) + ' })',
          returnByValue: true,
        }, sessionId);
        throw new Error('Scenario ' + sc.name + ': dashboard never booted ' + ((probe.result && probe.result.value) || ''));
      }
      const evalRes = await cdp.send('Runtime.evaluate', {
        expression: '(async () => {\n' + sc.expr + '\n})()',
        awaitPromise: true,
        returnByValue: true,
      }, sessionId);
      if (evalRes.exceptionDetails) {
        const desc = evalRes.exceptionDetails.exception && evalRes.exceptionDetails.exception.description;
        throw new Error('Scenario ' + sc.name + ' failed: ' + (desc || JSON.stringify(evalRes.exceptionDetails)) + '\npageErrors=' + JSON.stringify(pageErrors));
      }
      await new Promise(r => setTimeout(r, 150));
      const stateRes = await fetch(baseUrl + '/__test_state').then(r => r.json());
      results[sc.name] = {
        value: evalRes.result ? evalRes.result.value : null,
        state: stateRes,
        errors: pageErrors.slice(),
      };
    }

    ws.close();
    console.log(JSON.stringify(results));
  } finally {
    if (proc) {
      try { proc.kill('SIGTERM'); } catch {}
      await new Promise(r => setTimeout(r, 150));
      try { proc.kill('SIGKILL'); } catch {}
    }
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
  }
})().catch(err => {
  console.error(err && err.stack ? err.stack : String(err));
  process.exit(1);
});
"""


# ---------------------------------------------------------------------------
# Static UI Gate hygiene
# ---------------------------------------------------------------------------


class SecretVaultStaticGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.vault_js = SECRET_VAULT_JS.read_text(encoding="utf-8")
        cls.forms_js = APPROVAL_FORMS_JS.read_text(encoding="utf-8")
        cls.css = HYBRID_CSS.read_text(encoding="utf-8")
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        marker = cls.css.find("/* --- Phase 2 Track 3: Secret Vault UI")
        if marker == -1:
            raise AssertionError(
                "36-hybrid-bot-ui.css is missing the Phase 2 Track 3 Secret Vault section"
            )
        cls.vault_css = cls.css[marker:]

    def test_secret_vault_module_line_cap_and_trailing_newline(self) -> None:
        line_count = self.vault_js.count("\n") + (0 if self.vault_js.endswith("\n") else 1)
        self.assertLess(line_count, 2500, f"80-secret-vault.js is {line_count} lines (>= 2500)")
        self.assertTrue(self.vault_js.endswith("\n"), "80-secret-vault.js must end with a trailing newline")
        for symbol in (
            "ensureVaultAdminUnlocked",
            "vaultSubmitAdminKey",
            "setVaultAdminSession",
            "getVaultAdminToken",
            "renderVaultEntriesPanel",
            "renderVaultBotKeysPanel",
            "renderVaultLeasesPanel",
            "renderVaultAuditPanel",
            "showVaultKeyReveal",
            "openSecretVaultDialog",
        ):
            self.assertIn(symbol, self.vault_js, f"80-secret-vault.js missing {symbol}")

    def test_kind_placeholder_advertises_only_supported_vault_kinds(self) -> None:
        self.assertIn("kindInput.placeholder = 'api_key, login, token, generic';", self.vault_js)
        self.assertNotIn("api_key, token, password, pem", self.vault_js)

    def test_zero_innerhtml_and_no_browser_storage_token_persistence(self) -> None:
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            self.assertNotIn(forbidden, self.vault_js, f"80-secret-vault.js must not use {forbidden}")
            self.assertNotIn(forbidden, self.forms_js, f"12-approval-forms.js must not use {forbidden}")
        self.assertNotIn(EM_DASH, self.vault_js, "80-secret-vault.js must not contain U+2014 em dashes")
        self.assertNotIn(EM_DASH, self.forms_js, "12-approval-forms.js must not contain U+2014 em dashes")
        self.assertNotIn(EM_DASH, self.vault_css, "Secret Vault CSS section must not contain U+2014 em dashes")
        self.assertNotIn("localStorage", self.vault_js, "80-secret-vault.js must never touch localStorage")
        self.assertNotIn("sessionStorage", self.vault_js, "80-secret-vault.js must never touch sessionStorage")
        for symbol in (
            "ap-secret-target",
            "ap-secret-input",
            "ap-secret-eye",
            "ap-secret-pem-toggle",
            "ap-vault-lease",
            "approvalRequiresVaultAdmin",
            "clearApprovalSecretInputs",
            "봇 요청 사유 (미검증)",
        ):
            self.assertIn(symbol, self.forms_js, f"12-approval-forms.js missing {symbol}")
        for symbol in (
            ".sv-dialog{",
            ".sv-locked{",
            ".sv-tabs{",
            ".sv-card{",
            ".sv-botkey-form{",
            ".sv-lease-expiry{",
            ".sv-audit-detail{",
            ".sv-key-banner{",
            ".top-actions .secret-vault-trigger{",
            ".ap-secret-target{",
            ".ap-vault-lease{",
            "prefers-reduced-motion:reduce",
        ):
            self.assertIn(symbol, self.vault_css, f"Secret Vault CSS missing {symbol}")

    def test_dashboard_html_contains_built_secret_vault_ui(self) -> None:
        for symbol in (
            "// Phase 2 Track 3: Secret Vault admin UI",
            ".sv-dialog{",
            ".ap-vault-lease{",
            'id="vaultUnlockDialog"',
            'id="secretVaultDialog"',
            'id="vaultKeyRevealDialog"',
            'id="vaultDialogUnlockForm"',
            'id="vaultTabEntries"',
            'id="vaultTabBotKeys"',
            'id="vaultTabLeases"',
            'id="vaultTabAudit"',
            "renderVaultLeasesPanel",
        ):
            self.assertIn(symbol, self.html, f"dashboard.html missing Secret Vault symbol {symbol!r}")

    def test_dashboard_build_parity_with_node_and_bun(self) -> None:
        script = ROOT / "scripts" / "build_dashboard.mjs"
        for runtime in ("node", "bun"):
            binary = shutil.which(runtime)
            if binary is None:
                self.fail(f"{runtime} is required for dashboard build parity checks")
            proc = subprocess.run(
                [binary, str(script), "--check"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            with self.subTest(runtime=runtime):
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"{runtime} build_dashboard --check failed (rc={proc.returncode}):\n"
                    f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
                )


# ---------------------------------------------------------------------------
# Real headless Chrome CDP behavior
# ---------------------------------------------------------------------------


class SecretVaultBrowserTests(unittest.TestCase):
    results: dict[str, dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        chrome = _find_chrome_binary()
        node = shutil.which("node")
        if chrome is None or node is None:
            raise AssertionError(
                f"Headless Chrome tests require chrome and node (chrome={chrome!r}, node={node!r})"
            )
        fixture = _make_base_fixture()
        cls.stop_event = threading.Event()
        handler = _make_handler(fixture, cls.stop_event)
        cls.server = _QuietThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.server_thread = threading.Thread(
            target=cls.server.serve_forever, name="secret-vault-http", daemon=True
        )
        cls.server_thread.start()
        base_url = "http://127.0.0.1:%d" % cls.server.server_address[1]

        with tempfile.TemporaryDirectory(prefix="secret_vault_cdp_") as tmp:
            js_path = Path(tmp) / "run_cdp.js"
            js_path.write_text(_HARNESS_JS, encoding="utf-8")
            proc = subprocess.run(
                [node, str(js_path), chrome, base_url, json.dumps(_SCENARIOS, ensure_ascii=False)],
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
            )
        if proc.returncode != 0:
            raise AssertionError(
                f"Headless Chrome CDP secret vault harness failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        cls.results = json.loads(lines[-1])

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "server", None):
            cls.stop_event.set()
            cls.server.shutdown()
            cls.server.server_close()

    @staticmethod
    def _requests(result: dict[str, Any], method: str, path: str) -> list[dict[str, Any]]:
        return [
            r
            for r in result["state"]["requests"]
            if r["method"] == method and r["path"] == path
        ]

    @staticmethod
    def _storage_has_nothing(storage: dict[str, Any], needles: list[str]) -> None:
        values = [str(v or "") for store in storage.values() for v in store.values()]
        for needle in needles:
            for value in values:
                if needle in value:
                    raise AssertionError(f"browser storage leaked {needle!r}: {storage}")

    def test_vault_modal_opens_locked_and_keeps_admin_token_only_in_memory(self) -> None:
        result = self.results["vault_lock_unlock_tabs"]
        value = result["value"]
        self.assertTrue(value["triggerPresent"], "Vault trigger button must be mounted in dashboard.html")
        self._storage_has_nothing(value["storageBefore"], [VAULT_SESSION_TOKEN, VAULT_ADMIN_KEY])

        locked = value["lockedState"]
        self.assertTrue(locked["open"])
        self.assertTrue(locked["lockedVisible"], "Locked view must be visible before unlock")
        self.assertTrue(locked["bodyHidden"])
        self.assertTrue(locked["setupHidden"])
        self.assertIn(locked["badge"], ("잠김", "Locked"))
        self.assertEqual(locked["adminInputType"], "password")
        self.assertTrue(locked["hasUnlockForm"])

        unlocked = value["unlockedState"]
        self.assertTrue(unlocked["bodyVisible"])
        self.assertTrue(unlocked["lockedHidden"])
        self.assertIn(unlocked["badge"], ("잠금 해제됨", "Unlocked"))
        self.assertEqual(unlocked["token"], VAULT_SESSION_TOKEN)
        self.assertTrue(unlocked["keyInputCleared"], "Admin key input must clear after unlock")
        self.assertIn("openai_api_key", unlocked["entries"])
        self.assertEqual(unlocked["hintText"], "\u2022\u2022\u2022\u20221234")
        self.assertFalse(unlocked["plaintextInDom"], "Plaintext secret must never be rendered")
        self.assertFalse(unlocked["plaintextInText"], "Plaintext secret must never be rendered as text")
        self.assertTrue(all(unlocked["tabsPresent"]), "All four Vault tabs must be present")
        self.assertEqual(unlocked["activeTab"], "vaultTabEntries")
        self.assertFalse(unlocked["storageWithToken"], "Session token must never be persisted")
        self.assertFalse(unlocked["storageWithAdminKey"], "Admin key must never be persisted")
        self.assertFalse(unlocked["storageWithPlaintext"], "Plaintext secret must never be persisted")

        unlock_posts = self._requests(result, "POST", "/api/vault/unlock")
        self.assertTrue(unlock_posts, "Unlock must POST /api/vault/unlock")
        self.assertEqual(unlock_posts[0]["body"], {"admin_key": VAULT_ADMIN_KEY})
        self.assertIsNone(
            unlock_posts[0]["headers"]["x-vault-admin-token"],
            "Unlock request must not pre-send a vault admin token",
        )
        for path in ("/api/vault/entries", "/api/vault/bot-keys", "/api/vault/leases", "/api/vault/audit"):
            gets = self._requests(result, "GET", path)
            self.assertTrue(gets, f"Expected GET {path}")
            self.assertTrue(
                any(g["headers"]["x-vault-admin-token"] == VAULT_SESSION_TOKEN for g in gets),
                f"GET {path} must send X-Vault-Admin-Token",
            )

        self.assertIn("1", value["botKeysBefore"])
        self.assertTrue(value["rawKey"].startswith("vbt_"), "Issued bot key must be raw vbt_ value")
        self.assertEqual(value["revealInputType"], "text")
        self.assertEqual(value["copiedRawKey"], value["rawKey"], "Copy button must copy the one-time raw key")
        self.assertTrue("복사" in value["copyBtnText"] or "Copied" in value["copyBtnText"], f"Unexpected copy button text: {value['copyBtnText']!r}")
        self.assertIn("2", value["botKeysAfter"])
        self.assertIn("배포 봇 키", value["botKeyNewText"])
        self.assertFalse(value["rawKeyInDomAfterClose"], "Raw key must clear from DOM after closing reveal")
        issue_posts = self._requests(result, "POST", "/api/vault/bot-keys")
        self.assertTrue(issue_posts)
        self.assertEqual(issue_posts[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        self.assertEqual(issue_posts[0]["body"], {"bot_id": "bot", "label": "배포 봇 키"})
        self.assertTrue(value["botKeyRevoked"], "Bot key revoke must update card state")
        revoke_deletes = self._requests(result, "DELETE", "/api/vault/bot-keys/2")
        self.assertTrue(revoke_deletes, "Bot key revoke must DELETE /api/vault/bot-keys/<id>")
        self.assertEqual(revoke_deletes[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        self.assertFalse(
            self._requests(result, "POST", "/api/vault/bot-keys/2/revoke"),
            "Bot key revoke must NOT use POST /revoke",
        )

        lease_before = value["leaseBefore"]
        self.assertEqual(lease_before["status"], "active")
        self.assertTrue(lease_before["hasRevoke"], "Active lease must expose revoke")
        self.assertIn("openai_api_key", lease_before["text"])
        self.assertIn("bot", lease_before["text"])
        lease_after = value["leaseAfter"]
        self.assertEqual(lease_after["status"], "revoked")
        self.assertFalse(lease_after["hasRevoke"], "Revoked lease must not expose revoke")
        self.assertIn("폐기", lease_after["text"])
        revoke_posts = self._requests(result, "POST", "/api/vault/leases/1/revoke")
        self.assertTrue(revoke_posts)
        self.assertEqual(revoke_posts[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)

        self.assertEqual(value["audit"]["count"], 1)
        self.assertIn("secret.read", value["audit"]["text"])
        self.assertIn("openai_api_key", value["audit"]["text"])

    def test_vault_entry_default_form_succeeds_with_valid_inject_header(self) -> None:
        result = self.results["vault_entry_default_form"]
        value = result["value"]
        self.assertTrue(value["formHeaderBlank"], "Default Add Secret form starts with blank inject header")
        self.assertEqual(value["kindPlaceholder"], "api_key, login, token, generic")
        self.assertNotIn("password", value["kindPlaceholder"])
        self.assertNotIn("pem", value["kindPlaceholder"])
        self.assertIn("default_header_key", value["cardText"])
        self.assertIn("Authorization", value["cardText"])
        self.assertEqual(value["formError"], "")
        creates = self._requests(result, "POST", "/api/vault/entries")
        self.assertTrue(creates, "Default Add Secret form must POST /api/vault/entries")
        create = creates[0]
        self.assertEqual(create["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        body = create["body"]
        self.assertEqual(body["name"], "default_header_key")
        self.assertEqual(body["kind"], "generic")
        self.assertEqual(body["inject_header"], "Authorization")
        self.assertEqual(body["value"], "sk-default-header-value-1111")

    def test_vault_entry_create_rotate_delete_with_admin_header(self) -> None:
        result = self.results["vault_entry_create_rotate_delete"]
        value = result["value"]
        self.assertEqual(value["secretInputTypeBefore"], "password")

        after_create = value["afterCreate"]
        self.assertTrue(after_create["nameInputCleared"], "Password input must clear after save")
        self.assertFalse(after_create["plaintextInDom"], "Created plaintext secret must not remain in DOM")
        self.assertFalse(after_create["plaintextInStorage"], "Created plaintext secret must not enter storage")
        self.assertEqual(after_create["hint"], "\u2022\u2022\u2022\u20229999")
        self.assertIn("New API Key", after_create["cardText"])
        self.assertIn("new_api_key", after_create["cardText"])
        self.assertIn("api.example.com", after_create["cardText"])

        creates = self._requests(result, "POST", "/api/vault/entries")
        self.assertTrue(creates, "Create must POST /api/vault/entries")
        create = creates[0]
        self.assertEqual(create["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        body = create["body"]
        self.assertEqual(body["name"], "new_api_key")
        self.assertEqual(body["label"], "New API Key")
        self.assertEqual(body["kind"], "api_key")
        self.assertEqual(body["service_hint"], "api.example.com")
        self.assertEqual(body["inject_header"], "Authorization")
        self.assertEqual(body["inject_prefix"], "Bearer ")
        self.assertEqual(body["username"], "svc-user")
        self.assertEqual(body["allowed_bots"], ["bot"])
        self.assertTrue(body["allow_proxy"])
        self.assertTrue(body["allow_lease"])
        self.assertNotIn("proxy", body)
        self.assertNotIn("lease", body)
        self.assertEqual(body["value"], CREATE_ENTRY_PLAINTEXT)

        self.assertTrue(value["editState"]["nameReadOnly"])
        self.assertTrue(value["editState"]["cancelButtonPresent"])
        after_rotate = value["afterRotate"]
        self.assertEqual(after_rotate["hint"], "\u2022\u2022\u2022\u20227777")
        self.assertTrue(after_rotate["inputCleared"], "Password input must clear after rotation")
        self.assertFalse(after_rotate["plaintextInDom"], "Rotated plaintext secret must not remain in DOM")
        self.assertTrue(after_rotate["editCancelGone"])

        self.assertFalse(self._requests(result, "PUT", "/api/vault/entries/new_api_key"), "Rotate must NOT use PUT by name")
        patches = self._requests(result, "PATCH", "/api/vault/entries/2")
        self.assertTrue(patches, "Rotate must PATCH /api/vault/entries/<id>")
        self.assertEqual(patches[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        self.assertEqual(patches[0]["body"]["value"], ROTATE_ENTRY_PLAINTEXT)
        self.assertNotIn("proxy", patches[0]["body"])
        self.assertNotIn("lease", patches[0]["body"])

        after_delete = value["afterDelete"]
        self.assertFalse(after_delete["exists"])
        self.assertEqual(after_delete["remaining"], ["openai_api_key"])
        deletes = self._requests(result, "DELETE", "/api/vault/entries/2")
        self.assertTrue(deletes, "Delete must DELETE /api/vault/entries/<id>")
        self.assertEqual(deletes[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        self.assertFalse(self._requests(result, "DELETE", "/api/vault/entries/new_api_key"), "Delete must NOT use entry name")

        names = [e.get("name") for e in result["state"]["vault"]["entries"]]
        self.assertEqual(names, ["openai_api_key"])
        stored_dump = json.dumps(result["state"]["vault"], ensure_ascii=False)
        self.assertNotIn(CREATE_ENTRY_PLAINTEXT, stored_dump)
        self.assertNotIn(ROTATE_ENTRY_PLAINTEXT, stored_dump)

    def test_secret_field_approval_masks_plaintext_and_requires_inline_unlock(self) -> None:
        result = self.results["secret_field_approval"]
        value = result["value"]
        before = value["before"]
        self.assertEqual(before["inputType"], "password")
        self.assertEqual(before["eyePressed"], "false")
        self.assertEqual(before["targetVaultName"], "openai_api_key")
        self.assertEqual(before["targetName"], "vault://openai_api_key")
        self.assertIn("생성", before["targetLabel"], "Badge must mark vault create-only target")
        self.assertTrue(before["requiresAdmin"])
        self.assertIsNone(before["tokenBefore"], "Vault must start locked on a fresh page")

        self.assertEqual(value["afterEyeShow"], {"inputType": "text", "eyePressed": "true"})
        self.assertEqual(value["afterEyeHide"], {"inputType": "password", "eyePressed": "false"})

        plain = value["plainBefore"]
        self.assertFalse(plain["inChatText"], "Plaintext secret must not be written into chat text")
        self.assertFalse(plain["inChatHtml"], "Plaintext secret must not be written into chat HTML")
        self.assertFalse(plain["inStorage"], "Plaintext secret must not be written into browser storage")

        unlock = value["unlockState"]
        self.assertTrue(unlock["dialogOpen"], "Locked secret approval must open inline admin unlock")
        self.assertFalse(unlock["mainVaultOpen"])
        self.assertEqual(unlock["keyInputType"], "password")
        self.assertIsNone(unlock["tokenWhileLocked"])
        self.assertTrue(
            value["noDecideBeforeUnlock"],
            "Approval decide must not fire before the inline admin unlock succeeds",
        )

        after = value["after"]
        self.assertEqual(after["token"], VAULT_SESSION_TOKEN)
        self.assertTrue(after["unlockDialogClosed"])
        self.assertTrue(after["summaryContainsVaultRef"])
        self.assertFalse(after["summaryContainsPlaintext"], "Approved summary must mask the stored secret")
        self.assertFalse(after["chatHasPlaintext"], "Chat DOM must never contain the plaintext secret")
        self.assertFalse(after["storageHasPlaintext"], "Browser storage must never contain the plaintext secret")
        self.assertFalse(after["storageHasToken"], "Vault admin token must stay in memory only")
        self.assertFalse(after["storageHasAdminKey"], "Admin key must never be persisted")
        self.assertTrue(value["clearProbe"], "clearApprovalSecretInputs must clear secret inputs")

        decides = self._requests(result, "POST", "/api/approvals/501/decide")
        self.assertTrue(decides, "Expected POST /api/approvals/501/decide")
        body = decides[0]["body"]
        self.assertEqual(body["decision"], "approved")
        self.assertTrue(body["secret_capable"])
        self.assertEqual(body["answers"], {"api_key": SECRET_APPROVAL_PLAINTEXT})
        self.assertEqual(decides[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        payload = result["state"]["payloads"][0]
        self.assertEqual(payload["approval_id"], 501)
        self.assertEqual(payload["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        self.assertTrue(payload["payload"]["secret_capable"])
        unlocks = self._requests(result, "POST", "/api/vault/unlock")
        self.assertTrue(unlocks)
        self.assertEqual(unlocks[0]["body"], {"admin_key": VAULT_ADMIN_KEY})

    def test_vault_lease_approval_renders_untrusted_reason_and_requires_admin_header(self) -> None:
        result = self.results["vault_lease_approval"]
        value = result["value"]
        before = value["before"]
        self.assertTrue(before["hasBanner"])
        self.assertTrue(before["hasUntrustedLabel"], "Lease reason must be framed as untrusted")
        self.assertTrue(before["hasReason"])
        self.assertEqual(before["entryName"], "openai_api_key")
        self.assertEqual(before["botId"], "bot")
        self.assertEqual(before["ttlSeconds"], "120")
        self.assertIn("openai_api_key", before["bannerText"])
        self.assertIn("bot", before["bannerText"])
        self.assertIn("120", before["bannerText"])
        self.assertTrue(before["requiresAdmin"])
        self.assertIsNone(before["tokenBefore"])
        self.assertTrue(
            value["noDecideBeforeUnlock"],
            "Lease approval decide must wait for inline admin unlock",
        )
        self.assertEqual(value["token"], VAULT_SESSION_TOKEN)
        self.assertFalse(value["storageHasToken"])

        decides = self._requests(result, "POST", "/api/approvals/502/decide")
        self.assertTrue(decides)
        body = decides[0]["body"]
        self.assertEqual(body["decision"], "approved")
        self.assertTrue(body["secret_capable"])
        self.assertEqual(decides[0]["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)
        payload = result["state"]["payloads"][0]
        self.assertEqual(payload["approval_id"], 502)
        self.assertEqual(payload["headers"]["x-vault-admin-token"], VAULT_SESSION_TOKEN)

    def test_rejecting_secret_and_lease_cards_prompts_unlock_and_sends_admin_header(self) -> None:
        for scenario, approval_id in (
            ("secret_reject_approval", 501),
            ("vault_lease_reject_approval", 502),
        ):
            with self.subTest(scenario=scenario):
                result = self.results[scenario]
                value = result["value"]
                self.assertIsNone(value["tokenBefore"])
                self.assertTrue(
                    value["noDecideBeforeUnlock"],
                    "Reject must not fire before inline Vault admin unlock",
                )
                self.assertEqual(value["token"], VAULT_SESSION_TOKEN)
                self.assertTrue(value["unlockDialogClosed"])
                self.assertFalse(value["storageHasToken"])
                self.assertIsNotNone(value["payload"])
                self.assertEqual(value["payload"]["payload"]["decision"], "rejected")
                self.assertEqual(
                    value["payload"]["headers"]["x-vault-admin-token"],
                    VAULT_SESSION_TOKEN,
                )
                decides = self._requests(
                    result, "POST", f"/api/approvals/{approval_id}/decide"
                )
                self.assertTrue(decides)
                self.assertEqual(decides[0]["body"]["decision"], "rejected")
                self.assertEqual(
                    decides[0]["headers"]["x-vault-admin-token"],
                    VAULT_SESSION_TOKEN,
                )

    def test_responsive_vault_dialog_at_390px_and_1280px(self) -> None:
        for name, width in (("responsive_390", 390), ("responsive_1280", 1280)):
            with self.subTest(viewport=name):
                value = self.results[name]["value"]
                self.assertEqual(value["viewport"]["w"], width)
                rect = value["dlgRect"]
                self.assertGreater(rect["width"], 0)
                self.assertGreaterEqual(rect["left"], -0.5, f"{name}: dialog overflows left edge")
                self.assertLessEqual(
                    rect["right"], width + 0.5, f"{name}: dialog overflows right edge"
                )
                self.assertLessEqual(
                    rect["bottom"], value["viewport"]["h"] + 0.5, f"{name}: dialog taller than viewport"
                )
                self.assertLessEqual(value["dlgOverflowX"], 1, f"{name}: dialog horizontal overflow")
                self.assertLessEqual(value["bodyOverflowX"], 1, f"{name}: vault body horizontal overflow")
                self.assertLessEqual(
                    value["entriesPanelOverflowX"], 1, f"{name}: entries panel horizontal overflow"
                )
                self.assertLessEqual(
                    value["docOverflowX"], 1, f"{name}: document horizontal overflow"
                )
                self.assertTrue(
                    value["trigger"]["visible"],
                    f"{name}: vault trigger must be visible at this viewport",
                )
                self.assertGreaterEqual(value["trigger"]["left"], -0.5)
                self.assertLessEqual(value["trigger"]["right"], width + 0.5)
                self.assertEqual(value["tabsVisible"], 4)
                self.assertGreaterEqual(value["formColumns"], 1)
                if width >= 1280:
                    self.assertGreaterEqual(value["formColumns"], 2)

    def test_admin_key_web_setup_inline_unlock_change_and_env_lock(self) -> None:
        setup = self.results["admin_key_setup_dialog"]["value"]
        self.assertIn("16", setup["shortErr"])
        self.assertTrue(setup["shortCleared"])
        self.assertIn("일치", setup["mismatchErr"])
        self.assertTrue(setup["token"].startswith("vault-session-setup-"))
        self.assertTrue(setup["inputsCleared"])
        self.assertFalse(setup["storageLeaked"])

        inline = self.results["admin_key_inline_unlock_setup"]["value"]
        self.assertTrue(inline["dialogClosed"])
        self.assertTrue(inline["inputsCleared"])
        self.assertTrue(inline["decided"])
        self.assertTrue(inline["decideHeaderMatchesToken"])

        change = self.results["admin_key_change_flow"]["value"]
        self.assertIn("올바르지 않습니다", change["wrongErr"])
        self.assertNotEqual(change["oldToken"], change["newToken"])
        self.assertTrue(change["newToken"].startswith("vault-session-rotated-"))
        self.assertTrue(change["detailsClosed"])
        self.assertTrue(change["bodyVisible"])
        self.assertTrue(change["inputsCleared"])

        env_locked = self.results["admin_key_env_locked_notice"]["value"]
        self.assertIn("CLAUDE_PEERS_VAULT_ADMIN_KEY", env_locked["noticeText"])
        self.assertFalse(env_locked["hasChangeForm"])

        blocked = self.results["admin_key_blocked_banner"]["value"]
        self.assertTrue(blocked["formHidden"])
        self.assertIn("마스터 키", blocked["blockedText"])

    def test_zero_console_and_page_errors_in_all_scenarios(self) -> None:
        for name, result in self.results.items():
            with self.subTest(scenario=name):
                errors = list(result["errors"])
                if name == "admin_key_change_flow":
                    # Intentional wrong current_admin_key probe produces one 403 network log.
                    errors = [
                        e for e in errors
                        if e != "log.network: Failed to load resource: the server responded with a status of 403 (Forbidden)"
                    ]
                    self.assertEqual(
                        len(result["errors"]) - len(errors),
                        1,
                        f"Expected exactly one intentional 403 network log in {name}: {result['errors']}",
                    )
                self.assertEqual(
                    errors,
                    [],
                    f"Scenario {name} produced console/page errors: {errors}",
                )


if __name__ == "__main__":
    unittest.main()
