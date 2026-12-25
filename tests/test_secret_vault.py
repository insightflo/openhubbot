"""Phase 2 Track 1 — Broker Encrypted Secret Vault security contracts.

Covers (against the real sources):
  * fail-closed preconditions (503 vault_unconfigured / vault_key_mismatch)
  * human unlock sessions + per-source-IP rate limiting + bot auth isolation
  * AES-256-GCM storage, AAD-bound re-encryption, master key file + fingerprint
  * dedicated vault redactor + trace sanitizer integration
  * per-bot vault keys (masked listing, revocation, identity never from request)
  * approval type:"secret" (create-only, no plaintext/hint anywhere) + PEM preservation
  * hardened proxy fetch (scope/ACL/service_hint, HTTPS/443, headers, redirects,
    compression, 1MB cap, response/header redaction, 256KB truncation)
  * one-time lease lifecycle + invalidation (rotation/ACL/key revoke/expiry/delete)
  * child-process env scrubbing across all spawn sites
"""

from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

TOKEN = "test-secret-vault-hub-token-1234567890"
ADMIN = "test-secret-vault-admin-key-1234567890"
MASTER = "a" * 64
HINT_MASK = "••••••••"

VAULT_TS = json.dumps(str(REPO_ROOT / "broker" / "vault.ts"))
INSPECTOR_TS = json.dumps(str(REPO_ROOT / "broker" / "inspector.ts"))

BUN_PRELUDE = """
import { Database } from "bun:sqlite";
import { existsSync, mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import * as V from %s;
import { sanitizeTracePayload } from %s;

const ENV = {
  CLAUDE_PEERS_HUB_TOKEN: %s,
  CLAUDE_PEERS_VAULT_ADMIN_KEY: %s,
  CLAUDE_PEERS_VAULT_MASTER_KEY: %s,
};

function makeDb() {
  const db = new Database(":memory:");
  db.run("CREATE TABLE hub_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
  return db;
}

function errorOf(fn) {
  try {
    fn();
    return null;
  } catch (e) {
    if (e instanceof V.VaultHttpError) return { status: e.status, code: e.code, message: e.message };
    return { status: 0, code: "other", message: String(e) };
  }
}

async function asyncErrorOf(fn) {
  try {
    await fn();
    return null;
  } catch (e) {
    if (e instanceof V.VaultHttpError) return { status: e.status, code: e.code, message: e.message };
    return { status: 0, code: "other", message: String(e) };
  }
}

function makeVault(opts = {}) {
  const db = opts.db ?? makeDb();
  const calls = [];
  const resolveCalls = [];
  const transport = opts.transport ?? (async (req) => {
    calls.push(req);
    return { status: 200, headers: { "content-type": "application/json" }, body: Buffer.from("ok") };
  });
  const vault = V.createVaultModule({
    db,
    env: opts.env ?? ENV,
    dbDir: opts.dbDir ?? "/tmp",
    now: opts.now,
    getRequestIp: opts.getRequestIp,
    resolveTargetFn: opts.resolveTargetFn ?? (async (raw, o) => {
      resolveCalls.push({ raw, opts: o });
      return { url: new URL(raw), address: "93.184.216.34", family: 4 };
    }),
    transport,
  });
  return { db, vault, calls, resolveCalls };
}
""" % (VAULT_TS, INSPECTOR_TS, json.dumps(TOKEN), json.dumps(ADMIN), json.dumps(MASTER))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def run_bun_json(body: str, timeout: float = 60.0) -> dict:
    script = BUN_PRELUDE + "\n" + body
    with tempfile.NamedTemporaryFile("w", suffix=".ts", delete=False, encoding="utf-8") as handle:
        handle.write(script)
        path = handle.name
    try:
        proc = subprocess.run(
            ["bun", path],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if proc.returncode != 0:
        raise AssertionError(f"bun harness failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"bun harness produced no output\nSTDERR:\n{proc.stderr}")
    return json.loads(lines[-1])


def http_req(
    base: str,
    method: str,
    path: str,
    body: dict | None = None,
    headers: dict[str, str] | None = None,
    token: str | None = TOKEN,
    timeout: float = 8.0,
) -> tuple[int, dict]:
    req_headers: dict[str, str] = {}
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    if headers:
        req_headers.update(headers)
    data = None
    if body is not None:
        req_headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"{base}{path}", data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8") or "{}"
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {"_raw": raw}
            return resp.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8") or "{}"
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"_raw": raw}
        return exc.code, payload


def broker_env(
    db_path: Path,
    port: int,
    *,
    hub_token: str | None = TOKEN,
    admin: str | None = ADMIN,
    master: str | None = MASTER,
) -> dict[str, str]:
    env = os.environ.copy()
    for name in (
        "CLAUDE_PEERS_HUB_TOKEN",
        "HUB_TOKEN",
        "CLAUDE_PEERS_VAULT_ADMIN_KEY",
        "CLAUDE_PEERS_VAULT_MASTER_KEY",
    ):
        env.pop(name, None)
    env.update(
        {
            "CLAUDE_PEERS_PORT": str(port),
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_DB": str(db_path),
        }
    )
    if hub_token is not None and hub_token != "":
        env["CLAUDE_PEERS_HUB_TOKEN"] = hub_token
    if admin is not None:
        env["CLAUDE_PEERS_VAULT_ADMIN_KEY"] = admin
    if master is not None:
        env["CLAUDE_PEERS_VAULT_MASTER_KEY"] = master
    return env


def launch_broker(root: Path, **env_kwargs) -> dict:
    port = _free_port()
    db_path = root / "peers.db"
    env = broker_env(db_path, port, **env_kwargs)
    proc = subprocess.Popen(
        ["bun", str(REPO_ROOT / "broker.remote-hub.ts")],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 10.0
    last_error: Exception | None = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"broker exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=0.4) as resp:
                if resp.status == 200:
                    return {"proc": proc, "base": base, "db_path": db_path, "port": port}
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            time.sleep(0.05)
    proc.kill()
    raise AssertionError(f"timed out waiting for broker health: {last_error}")


def stop_broker(info: dict) -> None:
    proc = info["proc"]
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def create_peer(base: str, alias: str, role: str, token: str | None = TOKEN) -> str:
    status, payload = http_req(
        base,
        "POST",
        "/api/peers",
        {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} peer"},
        token=token,
    )
    if status != 201:
        raise AssertionError(f"create peer failed: {status} {payload}")
    return str(payload["id"])


class PureHelpersTests(unittest.TestCase):
    def test_scrub_vault_env_and_child_process(self) -> None:
        result = run_bun_json(
            """
const base = {
  KEEP_ME: "1",
  CLAUDE_PEERS_VAULT_ADMIN_KEY: "secret-admin",
  CLAUDE_PEERS_VAULT_MASTER_KEY: "secret-master",
};
const scrubbed = V.scrubVaultEnv(base);
const proc = Bun.spawn(["/usr/bin/env"], {
  env: V.scrubVaultEnv({ ...process.env, ...base }),
  stdout: "pipe",
});
const text = await new Response(proc.stdout).text();
await proc.exited;
console.log(JSON.stringify({
  scrubbedHasAdmin: Object.hasOwn(scrubbed, "CLAUDE_PEERS_VAULT_ADMIN_KEY"),
  scrubbedHasMaster: Object.hasOwn(scrubbed, "CLAUDE_PEERS_VAULT_MASTER_KEY"),
  keep: scrubbed.KEEP_ME,
  childHasAdmin: text.includes("CLAUDE_PEERS_VAULT_ADMIN_KEY="),
  childHasMaster: text.includes("CLAUDE_PEERS_VAULT_MASTER_KEY="),
  childKeep: text.includes("KEEP_ME=1"),
  originalHasAdmin: Object.hasOwn(base, "CLAUDE_PEERS_VAULT_ADMIN_KEY"),
}));
"""
        )
        self.assertFalse(result["scrubbedHasAdmin"])
        self.assertFalse(result["scrubbedHasMaster"])
        self.assertEqual(result["keep"], "1")
        self.assertFalse(result["childHasAdmin"])
        self.assertFalse(result["childHasMaster"])
        self.assertTrue(result["childKeep"])
        self.assertTrue(result["originalHasAdmin"])

    def test_non_loopback_peer_ignores_spoofed_proxy_headers(self) -> None:
        result = run_bun_json(
            """
const db = makeDb();
const vault = V.createVaultModule({
  db,
  env: ENV,
  dbDir: "/tmp",
  // Simulate a real non-loopback TCP peer; headers below are attacker-controlled.
  getRequestIp: () => "198.51.100.77",
});
async function attempt(adminKey, spoofIndex) {
  const url = new URL("http://hub.local/api/vault/unlock");
  const req = new Request(url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-forwarded-for": `192.0.2.${spoofIndex}, 203.0.113.9`,
      "cf-connecting-ip": `192.0.2.${spoofIndex + 10}`,
      "x-real-ip": `192.0.2.${spoofIndex + 20}`,
    },
    body: JSON.stringify({ admin_key: adminKey }),
  });
  const res = await vault.handleRoute(req, url, "/api/vault/unlock", "POST");
  return { status: res.status, body: await res.json() };
}
const failures = [];
for (let i = 0; i < 5; i++) failures.push((await attempt("wrong-admin-key-0000", i)).status);
const sixth = await attempt(%s, 99);
const rotating = [];
for (let i = 0; i < 3; i++) rotating.push((await attempt(%s, 100 + i)).status);
console.log(JSON.stringify({ failures, sixth, rotating }));
""" % (json.dumps(ADMIN), json.dumps(ADMIN))
        )
        self.assertEqual(result["failures"], [403, 403, 403, 403, 403], result)
        self.assertEqual(result["sixth"]["status"], 429, result)
        self.assertEqual(result["sixth"]["body"]["error"], "rate_limited")
        self.assertEqual(result["rotating"], [429, 429, 429], result)

    def test_unknown_peer_ignores_spoofed_proxy_headers(self) -> None:
        result = run_bun_json(
            """
const db = makeDb();
const vault = V.createVaultModule({
  db,
  env: ENV,
  dbDir: "/tmp",
  // No socket peer info (unknown peer); forwarded headers must never be trusted.
  getRequestIp: () => "",
});
async function attempt(adminKey, spoofIndex) {
  const url = new URL("http://hub.local/api/vault/unlock");
  const req = new Request(url, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-forwarded-for": `192.0.2.${spoofIndex}, 203.0.113.9`,
      "cf-connecting-ip": `192.0.2.${spoofIndex + 10}`,
      "x-real-ip": `192.0.2.${spoofIndex + 20}`,
    },
    body: JSON.stringify({ admin_key: adminKey }),
  });
  const res = await vault.handleRoute(req, url, "/api/vault/unlock", "POST");
  return { status: res.status, body: await res.json() };
}
const failures = [];
for (let i = 0; i < 5; i++) failures.push((await attempt("wrong-admin-key-0000", i)).status);
const sixth = await attempt(%s, 99);
const rotating = [];
for (let i = 0; i < 3; i++) rotating.push((await attempt(%s, 100 + i)).status);
console.log(JSON.stringify({ failures, sixth, rotating }));
""" % (json.dumps(ADMIN), json.dumps(ADMIN))
        )
        self.assertEqual(result["failures"], [403, 403, 403, 403, 403], result)
        self.assertEqual(result["sixth"]["status"], 429, result)
        self.assertEqual(result["sixth"]["body"]["error"], "rate_limited")
        self.assertEqual(result["rotating"], [429, 429, 429], result)

    def test_unlock_rate_limit_bucket_map_is_bounded(self) -> None:
        result = run_bun_json(
            """
const db = makeDb();
let call = 0;
let currentNow = Date.UTC(2026, 0, 1, 0, 0, 0);
const vault = V.createVaultModule({
  db,
  env: ENV,
  dbDir: "/tmp",
  now: () => new Date(currentNow),
  getRequestIp: () => `192.0.2.${call++}`,
});
for (let i = 0; i < 5000; i++) {
  const url = new URL("http://hub.local/api/vault/unlock");
  const req = new Request(url, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ admin_key: "wrong-admin-key-0000" }),
  });
  await vault.handleRoute(req, url, "/api/vault/unlock", "POST");
}
// Advance past the rate-limit window; expired buckets must be pruned on demand.
currentNow += 10 * 60_000;
const url = new URL("http://hub.local/api/vault/unlock");
const req = new Request(url, {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ admin_key: %s }),
});
const res = await vault.handleRoute(req, url, "/api/vault/unlock", "POST");
console.log(JSON.stringify({ status: res.status, attempts: call }));
""" % json.dumps(ADMIN)
        )
        self.assertEqual(result["status"], 200, result)
        self.assertEqual(result["attempts"], 5001, result)

    def test_hint_and_redactor_variants(self) -> None:
        secret = "sk_live_1234567890abcdef"
        special = 'ab cd/ef+gh?ij=kl"mn\n'
        short = "short-secret"
        result = run_bun_json(
            """
const secret = "sk_live_1234567890abcdef";
const special = 'ab cd/ef+gh?ij=kl"mn\\n';
const short = "short-secret";
const b64 = Buffer.from(secret, "utf8").toString("base64");
const urlenc = encodeURIComponent(special);
const jsonEsc = JSON.stringify(special).slice(1, -1);
const text = `raw=${secret} b64=${b64} special=${special} url=${urlenc} json=${jsonEsc} short=${short}`;
const redacted = V.redactVaultText(text, [secret, special, short]);
console.log(JSON.stringify({
  hintLong: V.vaultSafeHint(secret),
  hintShort: V.vaultSafeHint(short),
  mask: V.VAULT_HINT_MASK_VALUE,
  redacted,
  hasB64: redacted.includes(b64),
  hasUrl: redacted.includes(urlenc),
  hasJson: redacted.includes(jsonEsc),
  hasRaw: redacted.includes(secret),
  hasSpecial: redacted.includes(special),
  keepsShort: redacted.includes(short),
}));
"""
        )
        self.assertEqual(result["hintLong"], HINT_MASK + "cdef")
        self.assertEqual(result["hintShort"], HINT_MASK)
        self.assertFalse(result["hasB64"])
        self.assertFalse(result["hasUrl"])
        self.assertFalse(result["hasJson"])
        self.assertFalse(result["hasRaw"])
        self.assertFalse(result["hasSpecial"])
        self.assertTrue(result["keepsShort"])
        self.assertIn(HINT_MASK, result["redacted"])

    def test_validators(self) -> None:
        result = run_bun_json(
            """
const out = {
  names: {
    ok: V.validateVaultEntryName("my.secret_key-1"),
    upper: V.validateVaultEntryName("MySecret"),
    single: V.validateVaultEntryName("a"),
    traversal: V.validateVaultEntryName("../etc"),
  },
  hints: {
    ok: V.validateVaultServiceHint("API.Example.COM"),
    single: V.validateVaultServiceHint("localhost"),
    coKr: V.validateVaultServiceHint("co.kr"),
    com: V.validateVaultServiceHint("com"),
    githubRoot: V.validateVaultServiceHint("github.io"),
    githubSub: V.validateVaultServiceHint("evil.github.io"),
    vercelSub: V.validateVaultServiceHint("x.vercel.app"),
    ipv4: V.validateVaultServiceHint("1.2.3.4"),
    trailingDot: V.validateVaultServiceHint("api.example.com."),
  },
  headers: {
    defaultHdr: V.validateVaultInjectHeader(undefined),
    ok: V.validateVaultInjectHeader("X-API-Key"),
    host: V.validateVaultInjectHeader("Host"),
    contentLength: V.validateVaultInjectHeader("content-length"),
    proxy: V.validateVaultInjectHeader("Proxy-Authorization"),
    range: V.validateVaultInjectHeader("Range"),
    auth: V.validateVaultInjectHeader("Authorization"),
  },
  prefixes: {
    defaultPrefix: V.validateVaultInjectPrefix(undefined),
    empty: V.validateVaultInjectPrefix(""),
    crlf: V.validateVaultInjectPrefix("Bearer\\r\\nX-Injected: 1"),
    tooLong: V.validateVaultInjectPrefix("x".repeat(33)),
  },
};
console.log(JSON.stringify(out));
"""
        )
        self.assertEqual(result["names"]["ok"], "my.secret_key-1")
        self.assertIsNone(result["names"]["upper"])
        self.assertIsNone(result["names"]["single"])
        self.assertIsNone(result["names"]["traversal"])
        self.assertEqual(result["hints"]["ok"], "api.example.com")
        for key in ("single", "coKr", "com", "githubRoot", "githubSub", "vercelSub", "ipv4", "trailingDot"):
            self.assertIsNone(result["hints"][key], key)
        self.assertEqual(result["headers"]["defaultHdr"], "Authorization")
        self.assertEqual(result["headers"]["ok"], "X-API-Key")
        for key in ("host", "contentLength", "proxy", "range"):
            self.assertIsNone(result["headers"][key], key)
        self.assertEqual(result["headers"]["auth"], "Authorization")
        self.assertEqual(result["prefixes"]["defaultPrefix"], "Bearer ")
        self.assertEqual(result["prefixes"]["empty"], "")
        self.assertIsNone(result["prefixes"]["crlf"])
        self.assertIsNone(result["prefixes"]["tooLong"])

    def test_trace_sanitizer_redacts_vault_secret(self) -> None:
        secret = "sk_live_1234567890abcdef"
        short = "1234567890"
        result = run_bun_json(
            """
const secret = "sk_live_1234567890abcdef";
const short = "1234567890";
const b64 = Buffer.from(secret, "utf8").toString("base64");
const out = sanitizeTracePayload({
  spans: [{ kind: "event", detail: `leak ${secret} enc ${b64} short ${short}` }],
}, [secret]);
console.log(JSON.stringify({ out, raw: JSON.stringify(out) }));
"""
        )
        raw = result["raw"]
        self.assertNotIn(secret, raw)
        self.assertNotIn("c2tfbGl2ZV8xMjM0NTY3ODkwYWJjZGVm", raw)
        self.assertIn(short, raw)
        self.assertIn(HINT_MASK, raw)

    def test_spawn_sites_scrub_vault_env(self) -> None:
        auth_src = (REPO_ROOT / "hubbot_auth.ts").read_text(encoding="utf-8")
        voice_src = (REPO_ROOT / "broker" / "voice.ts").read_text(encoding="utf-8")
        update_sync_src = (REPO_ROOT / "broker" / "update_sync.ts").read_text(encoding="utf-8")
        wake_hooks_src = (REPO_ROOT / "broker" / "wake_hooks.ts").read_text(encoding="utf-8")
        entry_src = (REPO_ROOT / "scripts" / "docker-entrypoint.sh").read_text(encoding="utf-8")
        self.assertGreaterEqual(auth_src.count("env: scrubVaultEnv("), 4)
        self.assertIn("env: scrubVaultEnv(process.env)", voice_src)
        self.assertIn("env: scrubVaultEnv(process.env)", update_sync_src)
        self.assertIn("env: scrubVaultEnv(process.env)", wake_hooks_src)
        self.assertIn(
            "env -u CLAUDE_PEERS_VAULT_ADMIN_KEY -u CLAUDE_PEERS_VAULT_MASTER_KEY /app/bin/peers-hubbot &",
            entry_src,
        )
        for path in ("broker/vault.ts", "broker/inspector.ts", "hubbot_auth.ts", "broker/voice.ts"):
            src = (REPO_ROOT / path).read_text(encoding="utf-8")
            self.assertNotIn("configSecrets.add", src.replace("HUBBOT_CONFIG_KNOWN_SECRETS", ""))


class VaultCryptoAndMasterKeyTests(unittest.TestCase):
    def test_key_file_creation_fingerprint_and_mismatch(self) -> None:
        result = run_bun_json(
            """
const dir = mkdtempSync(join(tmpdir(), "vault-key-"));
const db = makeDb();
const envNoMaster = { ...ENV };
delete envNoMaster.CLAUDE_PEERS_VAULT_MASTER_KEY;
const vault = V.createVaultModule({ db, env: envNoMaster, dbDir: dir });
const first = vault.resolveMasterKey();
const file = join(dir, ".vault.key");
const fileMode = statSync(file).mode & 0o777;
const fileContents = readFileSync(file, "utf8").trim();
const fpRow = db.query("SELECT value FROM hub_settings WHERE key = ?").get("vault_master_key_fingerprint");
const second = vault.resolveMasterKey();
vault.insertEntry({ name: "entry-one", label: "One", kind: "api_key", value: "secret-value-1234567890" });

const envOtherMaster = { ...envNoMaster, CLAUDE_PEERS_VAULT_MASTER_KEY: "b".repeat(64) };
const mismatchVault = V.createVaultModule({ db, env: envOtherMaster, dbDir: dir });
const mismatch = errorOf(() => mismatchVault.resolveMasterKey());

rmSync(file);
const missingWithEntries = errorOf(() => vault.resolveMasterKey());

const db2 = makeDb();
const dir2 = mkdtempSync(join(tmpdir(), "vault-key2-"));
const missingNoEntries = (() => {
  const v = V.createVaultModule({ db: db2, env: envNoMaster, dbDir: dir2 });
  return v.resolveMasterKey().fingerprint;
})();

console.log(JSON.stringify({
  fileMode,
  fileHex64: /^[0-9a-f]{64}$/.test(fileContents),
  fileLen: fileContents.length,
  fpMatches: fpRow && fpRow.value === first.fingerprint,
  sameFingerprint: first.fingerprint === second.fingerprint,
  mismatch,
  missingWithEntries,
  missingNoEntriesLen: missingNoEntries.length,
}));
"""
        )
        self.assertEqual(result["fileMode"], 0o600)
        self.assertTrue(result["fileHex64"])
        self.assertEqual(result["fileLen"], 64)
        self.assertTrue(result["fpMatches"])
        self.assertTrue(result["sameFingerprint"])
        self.assertEqual(result["mismatch"]["status"], 503)
        self.assertEqual(result["mismatch"]["code"], "vault_key_mismatch")
        self.assertEqual(result["missingWithEntries"]["status"], 503)
        self.assertEqual(result["missingWithEntries"]["code"], "vault_key_mismatch")
        self.assertEqual(result["missingNoEntriesLen"], 64)

    def test_invalid_master_key_fails_closed_without_creating_file(self) -> None:
        result = run_bun_json(
            """
const dir = mkdtempSync(join(tmpdir(), "vault-badkey-"));
const envBad = { ...ENV, CLAUDE_PEERS_VAULT_MASTER_KEY: "not-a-valid-master-key" };
const vault = V.createVaultModule({ db: makeDb(), env: envBad, dbDir: dir });
const err = errorOf(() => vault.resolveMasterKey());
console.log(JSON.stringify({ err, keyFileExists: existsSync(join(dir, ".vault.key")) }));
"""
        )
        self.assertEqual(result["err"]["status"], 503)
        self.assertEqual(result["err"]["code"], "vault_unconfigured")
        self.assertFalse(result["keyFileExists"])

    def test_aes_gcm_roundtrip_aad_reencrypt_and_tamper(self) -> None:
        secret = "sk_live_1234567890abcdef"
        result = run_bun_json(
            """
const secret = "sk_live_1234567890abcdef";
const { db, vault } = makeVault();
const inserted = vault.insertEntry({
  name: "svc", label: "Svc", kind: "api_key",
  service_hint: "api.example.com", value: secret,
  allowed_bots: ["bot-a"], allow_proxy: true, allow_lease: true,
});
const row1 = db.query("SELECT * FROM secret_vault_entries WHERE id = ?").get(inserted.id);
const ivBytes = Buffer.from(row1.iv_b64, "base64").length;
const tagBytes = Buffer.from(row1.tag_b64, "base64").length;
const ctBytes = Buffer.from(row1.ciphertext_b64, "base64").length;

vault.patchEntry(inserted.id, { service_hint: "api2.example.com" });
const row2 = db.query("SELECT * FROM secret_vault_entries WHERE id = ?").get(inserted.id);
vault.patchEntry(inserted.id, { service_hint: "api.example.com" });
const row3 = db.query("SELECT * FROM secret_vault_entries WHERE id = ?").get(inserted.id);

const badTag = Buffer.from(row3.tag_b64, "base64");
badTag[0] ^= 0xff;
db.run("UPDATE secret_vault_entries SET tag_b64 = ? WHERE id = ?", [badTag.toString("base64"), inserted.id]);
const tamperErr = await asyncErrorOf(() => vault.proxyFetch(
  { bot_id: "bot-a", key_id: 1 },
  { vault_entry: "svc", method: "GET", url: "https://api.example.com/x" },
));

vault.patchEntry(inserted.id, { value: "rotated-secret-1234567890" });
const row4 = db.query("SELECT * FROM secret_vault_entries WHERE id = ?").get(inserted.id);
const secrets = vault.collectSecretsForRedaction();
const audit = db.query("SELECT action, detail FROM secret_vault_audit ORDER BY id ASC").all();
console.log(JSON.stringify({
  ivBytes, tagBytes, ctBytes,
  ivChanged1: row1.iv_b64 !== row2.iv_b64,
  ivChanged2: row2.iv_b64 !== row3.iv_b64,
  keyVersion1: row1.key_version,
  keyVersion2: row2.key_version,
  keyVersion3: row3.key_version,
  keyVersion4: row4.key_version,
  tamperErr,
  secrets,
  auditHasSecret: JSON.stringify(audit).includes(secret),
}));
"""
        )
        self.assertEqual(result["ivBytes"], 12)
        self.assertEqual(result["tagBytes"], 16)
        self.assertEqual(result["ctBytes"], len(secret.encode("utf-8")))
        self.assertTrue(result["ivChanged1"])
        self.assertTrue(result["ivChanged2"])
        self.assertEqual(result["keyVersion1"], 1)
        self.assertEqual(result["keyVersion2"], 2)
        self.assertEqual(result["keyVersion3"], 3)
        self.assertEqual(result["keyVersion4"], 4)
        self.assertEqual(result["tamperErr"]["status"], 500)
        self.assertEqual(result["tamperErr"]["code"], "vault_decrypt_failed")
        self.assertEqual(result["secrets"], ["rotated-secret-1234567890"])
        self.assertFalse(result["auditHasSecret"])

    def test_hint_and_duplicate_entry_create_only(self) -> None:
        long_secret = "sk_live_1234567890abcdef"
        short_secret = "tiny"
        result = run_bun_json(
            """
const { db, vault } = makeVault();
vault.insertEntry({ name: "long-secret", label: "L", kind: "api_key", value: "sk_live_1234567890abcdef" });
vault.insertEntry({ name: "short-secret", label: "S", kind: "generic", value: "tiny" });
const dup = errorOf(() => vault.insertEntry({ name: "long-secret", label: "L2", kind: "api_key", value: "other-value-1234567890" }));
const rows = db.query("SELECT name, hint, key_version FROM secret_vault_entries ORDER BY id").all();
const secrets = vault.collectSecretsForRedaction();
console.log(JSON.stringify({ dup, rows, secrets }));
"""
        )
        self.assertEqual(result["dup"]["status"], 409)
        self.assertEqual(result["dup"]["code"], "vault_entry_exists")
        rows = {row["name"]: row for row in result["rows"]}
        self.assertEqual(rows["long-secret"]["hint"], HINT_MASK + "cdef")
        self.assertEqual(rows["long-secret"]["key_version"], 1)
        self.assertEqual(rows["short-secret"]["hint"], HINT_MASK)
        self.assertIn(long_secret, result["secrets"])
        self.assertIn(short_secret, result["secrets"])


class ProxyFetchHardeningTests(unittest.TestCase):
    def test_acl_service_hint_and_short_secret(self) -> None:
        result = run_bun_json(
            """
const { db, vault, calls } = makeVault();
const secret = "sk_live_1234567890abcdef";
vault.insertEntry({ name: "ok", label: "OK", kind: "api_key", service_hint: "api.example.com", value: secret, allowed_bots: ["bot-a"], allow_proxy: true });
vault.insertEntry({ name: "no-proxy", label: "NP", kind: "api_key", service_hint: "api.example.com", value: secret, allowed_bots: ["bot-a"], allow_proxy: false });
vault.insertEntry({ name: "other-bot", label: "OB", kind: "api_key", service_hint: "api.example.com", value: secret, allowed_bots: ["bot-b"], allow_proxy: true });
vault.insertEntry({ name: "no-hint", label: "NH", kind: "api_key", value: secret, allowed_bots: ["bot-a"], allow_proxy: true });
vault.insertEntry({ name: "short", label: "SH", kind: "api_key", service_hint: "api.example.com", value: "short-secret", allowed_bots: ["bot-a"], allow_proxy: true });
vault.insertEntry({ name: "subs", label: "SU", kind: "api_key", service_hint: "api.example.com", allow_subdomains: true, value: secret, allowed_bots: ["bot-a"], allow_proxy: true });

const authA = { bot_id: "bot-a", key_id: 1 };
const baseReq = { method: "GET", url: "https://api.example.com/v1" };
const noProxy = await asyncErrorOf(() => vault.proxyFetch(authA, { ...baseReq, vault_entry: "no-proxy" }));
const otherBot = await asyncErrorOf(() => vault.proxyFetch(authA, { ...baseReq, vault_entry: "other-bot" }));
const noHint = await asyncErrorOf(() => vault.proxyFetch(authA, { ...baseReq, vault_entry: "no-hint" }));
const mismatch = await asyncErrorOf(() => vault.proxyFetch(authA, { ...baseReq, url: "https://evil.example.com/v1", vault_entry: "ok" }));
const short = await asyncErrorOf(() => vault.proxyFetch(authA, { ...baseReq, vault_entry: "short" }));
const sub = await vault.proxyFetch(authA, { ...baseReq, url: "https://us.api.example.com/v1", vault_entry: "subs" });
const exact = await vault.proxyFetch(authA, { ...baseReq, vault_entry: "ok" });
const audit = db.query("SELECT action, detail FROM secret_vault_audit").all();
console.log(JSON.stringify({
  noProxy, otherBot, noHint, mismatch, short,
  subOk: sub.ok, exactOk: exact.ok,
  callCount: calls.length,
  auditActions: audit.map(a => a.action),
  auditHasShortDenied: audit.some(a => a.action === "denied" && (a.detail || "").includes("secret_too_short_for_proxy")),
}));
"""
        )
        self.assertEqual(result["noProxy"]["status"], 403)
        self.assertEqual(result["otherBot"]["status"], 403)
        self.assertEqual(result["noHint"]["status"], 403)
        self.assertEqual(result["noHint"]["code"], "service_hint_mismatch")
        self.assertEqual(result["mismatch"]["status"], 403)
        self.assertEqual(result["mismatch"]["code"], "service_hint_mismatch")
        self.assertEqual(result["short"]["status"], 400)
        self.assertEqual(result["short"]["code"], "secret_too_short_for_proxy")
        self.assertTrue(result["subOk"])
        self.assertTrue(result["exactOk"])
        self.assertEqual(result["callCount"], 2)
        self.assertTrue(result["auditHasShortDenied"])

    def test_proxy_request_validation(self) -> None:
        result = run_bun_json(
            """
const { vault } = makeVault();
const secret = "sk_live_1234567890abcdef";
vault.insertEntry({ name: "svc", label: "S", kind: "api_key", service_hint: "api.example.com", value: secret, allowed_bots: ["bot-a"], allow_proxy: true });
const auth = { bot_id: "bot-a", key_id: 1 };
const run = (payload) => asyncErrorOf(() => vault.proxyFetch(auth, payload));
const out = {
  vaultUrl: await run({ vault_entry: "svc", method: "GET", url: "vault://svc/value" }),
  httpUrl: await run({ vault_entry: "svc", method: "GET", url: "http://api.example.com/x" }),
  wrongPort: await run({ vault_entry: "svc", method: "GET", url: "https://api.example.com:8443/x" }),
  headerVault: await run({ vault_entry: "svc", method: "GET", url: "https://api.example.com/x", headers: { "X-vault://x": "1" } }),
  hostHeader: await run({ vault_entry: "svc", method: "GET", url: "https://api.example.com/x", headers: { Host: "evil.example.com" } }),
  rangeHeader: await run({ vault_entry: "svc", method: "GET", url: "https://api.example.com/x", headers: { Range: "bytes=0-10" } }),
  injectHeader: await run({ vault_entry: "svc", method: "GET", url: "https://api.example.com/x", headers: { Authorization: "Bearer bot" } }),
  badTimeout: await run({ vault_entry: "svc", method: "GET", url: "https://api.example.com/x", timeout_ms: 999 }),
  badMethod: await run({ vault_entry: "svc", method: "HEAD", url: "https://api.example.com/x" }),
};
console.log(JSON.stringify(out));
"""
        )
        for key, value in result.items():
            self.assertEqual(value["status"], 400, key)
            self.assertEqual(value["code"], "invalid_proxy_request", key)

    def test_outbound_injection_headers_and_pinned_target(self) -> None:
        secret = "sk_live_1234567890abcdef"
        result = run_bun_json(
            """
const secret = "sk_live_1234567890abcdef";
const { vault, calls, resolveCalls } = makeVault();
vault.insertEntry({
  name: "svc", label: "S", kind: "api_key", service_hint: "api.example.com",
  inject_header: "X-API-Key", inject_prefix: "Key ", value: secret,
  allowed_bots: ["bot-a"], allow_proxy: true,
});
const res = await vault.proxyFetch(
  { bot_id: "bot-a", key_id: 1 },
  {
    vault_entry: "svc", method: "POST", url: "https://api.example.com:443/v1/test?q=1",
    headers: { "Content-Type": "application/json", "X-Trace": "abc" },
    body: '{"hello":"world"}',
  },
);
const call = calls[0];
console.log(JSON.stringify({
  resOk: res.ok,
  method: call.method,
  url: call.url.toString(),
  headers: call.headers,
  body: call.body,
  targetAddress: call.target.address,
  resolveOpts: resolveCalls[0].opts,
}));
"""
        )
        self.assertTrue(result["resOk"])
        self.assertEqual(result["method"], "POST")
        self.assertIn("/v1/test?q=1", result["url"])
        headers = result["headers"]
        self.assertEqual(headers.get("X-API-Key"), f"Key {secret}")
        self.assertNotIn("Authorization", headers)
        self.assertEqual(headers.get("Accept-Encoding"), "identity")
        self.assertEqual(headers.get("Content-Type"), "application/json")
        self.assertEqual(headers.get("X-Trace"), "abc")
        self.assertEqual(result["body"], '{"hello":"world"}')
        self.assertEqual(result["targetAddress"], "93.184.216.34")
        self.assertEqual(result["resolveOpts"], {"allowedPorts": [443]})

    def test_response_redaction_truncation_and_header_filtering(self) -> None:
        secret = "sk_live_1234567890abcdef"
        result = run_bun_json(
            """
const secret = "sk_live_1234567890abcdef";
const b64 = Buffer.from(secret, "utf8").toString("base64");
const urlenc = encodeURIComponent(secret);
const bodyText = `raw=${secret} b64=${b64} url=${urlenc} ` + "x".repeat(300000);
const headers = {
  "content-type": `application/json; leak=${secret}`,
  "x-request-id": `req-${b64}`,
  "ratelimit-remaining": `9-${secret}`,
  "set-cookie": `session=${secret}`,
  "content-encoding": "identity",
};
const { vault } = makeVault({
  transport: async () => ({ status: 200, headers, body: Buffer.from(bodyText, "utf8") }),
});
vault.insertEntry({ name: "svc", label: "S", kind: "api_key", service_hint: "api.example.com", value: secret, allowed_bots: ["bot-a"], allow_proxy: true });
const res = await vault.proxyFetch({ bot_id: "bot-a", key_id: 1 }, { vault_entry: "svc", method: "GET", url: "https://api.example.com/x" });
const headerJson = JSON.stringify(res.headers);
console.log(JSON.stringify({
  status: res.status,
  truncated: res.truncated,
  bodyLength: res.body.length,
  bodyHasRaw: res.body.includes(secret),
  bodyHasB64: res.body.includes(b64),
  bodyHasUrl: res.body.includes(urlenc),
  headersHaveRaw: headerJson.includes(secret),
  headersHaveB64: headerJson.includes(b64),
  headers,
  setCookiePresent: Object.hasOwn(res.headers, "set-cookie"),
  contentType: res.headers["content-type"],
  requestId: res.headers["x-request-id"],
  rateLimit: res.headers["ratelimit-remaining"],
}));
"""
        )
        self.assertEqual(result["status"], 200)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["bodyLength"], 256 * 1024)
        self.assertFalse(result["bodyHasRaw"])
        self.assertFalse(result["bodyHasB64"])
        self.assertFalse(result["bodyHasUrl"])
        self.assertFalse(result["headersHaveRaw"])
        self.assertFalse(result["headersHaveB64"])
        self.assertFalse(result["setCookiePresent"])
        self.assertIn(HINT_MASK, result["contentType"])
        self.assertIn(HINT_MASK, result["requestId"])
        self.assertIn(HINT_MASK, result["rateLimit"])

    def test_redirect_compressed_and_oversized_responses_blocked(self) -> None:
        result = run_bun_json(
            """
const secret = "sk_live_1234567890abcdef";
function vaultWith(transport) {
  const { vault } = makeVault({ transport });
  vault.insertEntry({ name: "svc", label: "S", kind: "api_key", service_hint: "api.example.com", value: secret, allowed_bots: ["bot-a"], allow_proxy: true });
  return vault;
}
const auth = { bot_id: "bot-a", key_id: 1 };
const req = { vault_entry: "svc", method: "GET", url: "https://api.example.com/x" };
const redirect = await asyncErrorOf(() => vaultWith(async () => ({ status: 302, headers: { location: "https://evil.example.com" }, body: Buffer.from("") })).proxyFetch(auth, req));
const compressed = await asyncErrorOf(() => vaultWith(async () => ({ status: 200, headers: { "content-encoding": "gzip" }, body: Buffer.from("x") })).proxyFetch(auth, req));
const tooLarge = await asyncErrorOf(() => vaultWith(async () => ({ status: 200, headers: {}, body: Buffer.alloc(1024 * 1024 + 1, 65) })).proxyFetch(auth, req));
console.log(JSON.stringify({ redirect, compressed, tooLarge }));
"""
        )
        self.assertEqual(result["redirect"]["status"], 400)
        self.assertEqual(result["redirect"]["code"], "redirect_blocked")
        self.assertEqual(result["compressed"]["status"], 400)
        self.assertEqual(result["compressed"]["code"], "compressed_response_blocked")
        self.assertEqual(result["tooLarge"]["status"], 502)
        self.assertEqual(result["tooLarge"]["code"], "response_too_large")


class LiveVaultBrokerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.broker = launch_broker(self.root)
        self.base = self.broker["base"]
        self.db_path = self.broker["db_path"]
        self.human = create_peer(self.base, "Owner", "human")
        self.bot_a = create_peer(self.base, "BotA", "bot")
        self.bot_b = create_peer(self.base, "BotB", "bot")
        self.admin = {"X-Vault-Admin-Token": ADMIN}

    def tearDown(self) -> None:
        stop_broker(self.broker)
        self.tmp.cleanup()

    def sqlite_all(self, query: str, params: tuple = ()) -> list[dict]:
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in con.execute(query, params).fetchall()]
        finally:
            con.close()

    def sqlite_exec(self, query: str, params: tuple = ()) -> None:
        con = sqlite3.connect(self.db_path)
        try:
            con.execute(query, params)
            con.commit()
        finally:
            con.close()

    def unlock(self) -> dict:
        status, payload = http_req(self.base, "POST", "/api/vault/unlock", {"admin_key": ADMIN})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertRegex(payload["token"], r"^[0-9a-f]{64}$")
        self.assertIn("expires_at", payload)
        return payload

    def create_entry(self, body: dict | None = None) -> dict:
        payload_body = {
            "name": "svc-key",
            "label": "Service Key",
            "kind": "api_key",
            "service_hint": "api.example.com",
            "value": "sk_live_1234567890abcdef",
            "allowed_bots": [self.bot_a],
            "allow_proxy": True,
            "allow_lease": False,
        }
        if body:
            payload_body.update(body)
        status, payload = http_req(self.base, "POST", "/api/vault/entries", payload_body, headers=self.admin)
        self.assertEqual(status, 201, payload)
        return payload["entry"]

    def create_bot_key(self, bot_id: str, label: str = "key") -> dict:
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/bot-keys",
            {"bot_id": bot_id, "label": label},
            headers=self.admin,
        )
        self.assertEqual(status, 201, payload)
        return payload

    def create_approval(self, fields: list | None = None, requester: str | None = None, title: str = "승인 요청") -> dict:
        body: dict = {
            "requester_id": requester or self.bot_a,
            "title": title,
            "summary": "검수 완료",
        }
        if fields is not None:
            body["fields"] = fields
        status, payload = http_req(self.base, "POST", "/api/approvals", body)
        self.assertEqual(status, 201, payload)
        return payload["approval"]

    def request_and_approve_lease(self, key: str, entry_name: str = "svc-key", reason: str = "need access", ttl: int = 120) -> int:
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": entry_name, "reason": reason, "ttl_seconds": ttl},
            headers={"X-Vault-Bot-Key": key},
        )
        self.assertEqual(status, 201, payload)
        approval_id = payload["approval"]["id"]
        status, decided = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {"decision": "approved", "decided_by": self.human},
            headers=self.admin,
        )
        self.assertEqual(status, 200, decided)
        leases = http_req(self.base, "GET", "/api/vault/leases", headers=self.admin)[1]["leases"]
        return int(leases[0]["id"])

    def test_unlock_session_crud_hint_and_validation(self) -> None:
        # HUB_TOKEN alone never authorizes vault CRUD.
        status, payload = http_req(self.base, "GET", "/api/vault/entries")
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "vault_human_auth_required")
        status, payload = http_req(self.base, "POST", "/api/vault/unlock", {"admin_key": "wrong-admin-key-0000"})
        self.assertEqual(status, 403)

        unlock = self.unlock()
        session_headers = {"X-Vault-Admin-Token": unlock["token"]}

        status, payload = http_req(self.base, "GET", "/api/vault/status", headers=session_headers)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload, {"ok": True, "configured": True, "unlocked": True})

        # Validation failures.
        base_body = {
            "name": "valid-name",
            "label": "L",
            "kind": "api_key",
            "service_hint": "api.example.com",
            "value": "sk_live_1234567890abcdef",
        }
        invalid_cases = [
            {"name": "X"},  # uppercase / name regex
            {"name": "a"},
            {"service_hint": "co.kr"},
            {"service_hint": "localhost"},
            {"service_hint": "evil.github.io"},
            {"service_hint": "1.2.3.4"},
            {"inject_header": "Host"},
            {"inject_prefix": "Bearer\r\nX"},
            {"value": "v" * 8193},
            {"value": ""},
            {"kind": "bogus"},
            {"label": "l" * 121},
        ]
        for override in invalid_cases:
            body = {**base_body, **override}
            with self.subTest(override=override):
                status, payload = http_req(self.base, "POST", "/api/vault/entries", body, headers=session_headers)
                self.assertEqual(status, 400, payload)
                self.assertIn(payload["error"], {
                    "invalid_name", "invalid_service_hint", "invalid_inject_header",
                    "invalid_inject_prefix", "invalid_value", "invalid_kind", "invalid_label",
                })

        entry = self.create_entry()
        self.assertEqual(entry["name"], "svc-key")
        self.assertEqual(entry["hint"], HINT_MASK + "cdef")
        self.assertNotIn("value", entry)
        entry_id = entry["id"]

        status, listing = http_req(self.base, "GET", "/api/vault/entries", headers=session_headers)
        self.assertEqual(status, 200)
        self.assertEqual(len(listing["entries"]), 1)
        self.assertEqual(listing["entries"][0]["hint"], HINT_MASK + "cdef")

        # Duplicate create is 409 and never overwrites the original.
        status, dup = http_req(
            self.base,
            "POST",
            "/api/vault/entries",
            {**base_body, "name": "svc-key", "value": "different-value-1234567890"},
            headers=session_headers,
        )
        self.assertEqual(status, 409, dup)
        self.assertEqual(dup["error"], "vault_entry_exists")
        rows_before = self.sqlite_all("SELECT ciphertext_b64, iv_b64, hint, key_version FROM secret_vault_entries WHERE id = ?", (entry_id,))
        self.assertEqual(len(rows_before), 1)

        # AAD change re-encrypts with a fresh IV and bumps key_version.
        status, patched = http_req(
            self.base,
            "PATCH",
            f"/api/vault/entries/{entry_id}",
            {"service_hint": "api2.example.com", "label": "Updated"},
            headers=session_headers,
        )
        self.assertEqual(status, 200, patched)
        self.assertEqual(patched["entry"]["key_version"], 2)
        rows_after = self.sqlite_all("SELECT ciphertext_b64, iv_b64, hint, key_version FROM secret_vault_entries WHERE id = ?", (entry_id,))
        self.assertNotEqual(rows_before[0]["iv_b64"], rows_after[0]["iv_b64"])
        self.assertNotEqual(rows_before[0]["ciphertext_b64"], rows_after[0]["ciphertext_b64"])
        self.assertEqual(rows_after[0]["hint"], HINT_MASK + "cdef")

        status, audit = http_req(self.base, "GET", "/api/vault/audit?limit=50", headers=session_headers)
        self.assertEqual(status, 200)
        actions = [item["action"] for item in audit["audit"]]
        self.assertIn("create", actions)
        self.assertIn("update", actions)
        self.assertNotIn("sk_live_1234567890abcdef", json.dumps(audit))

        status, deleted = http_req(self.base, "DELETE", f"/api/vault/entries/{entry_id}", headers=session_headers)
        self.assertEqual(status, 200, deleted)
        status, listing = http_req(self.base, "GET", "/api/vault/entries", headers=session_headers)
        self.assertEqual(listing["entries"], [])

    def test_bot_keys_masked_revocation_and_identity(self) -> None:
        key_a = self.create_bot_key(self.bot_a, "A key")
        key_b = self.create_bot_key(self.bot_b, "B key")
        self.assertRegex(key_a["key"], r"^vbt_[0-9a-f]{64}$")
        self.assertEqual(key_a["key_prefix"], key_a["key"][:12])

        status, listing = http_req(self.base, "GET", "/api/vault/bot-keys", headers=self.admin)
        self.assertEqual(status, 200)
        for row in listing["keys"]:
            self.assertNotIn("key", row)
            self.assertNotIn("key_hash", row)
            self.assertIn("key_prefix", row)
        status, denied = http_req(self.base, "GET", "/api/vault/bot-keys")
        self.assertEqual(status, 403)
        self.assertEqual(denied["error"], "vault_human_auth_required")

        self.create_entry({"name": "acl-entry", "allowed_bots": [self.bot_a], "allow_proxy": True})

        # Missing bot key -> 401.
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/proxy-fetch",
            {"vault_entry": "acl-entry", "method": "GET", "url": "https://api.example.com/x"},
        )
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "vault_bot_auth_required")

        # Bot B cannot spoof Bot A via query/header/body; DB row identity wins.
        status, denied = http_req(
            self.base,
            "POST",
            f"/api/vault/proxy-fetch?peer={self.bot_a}",
            {"vault_entry": "acl-entry", "method": "GET", "url": "https://api.example.com/x", "bot_id": self.bot_a},
            headers={"X-Vault-Bot-Key": key_b["key"], "X-Peer-Id": self.bot_a},
        )
        self.assertEqual(status, 403, denied)
        self.assertEqual(denied["error"], "vault_access_denied")

        # Bot A authenticates; invalid URL fails before any outbound fetch.
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/proxy-fetch",
            {"vault_entry": "acl-entry", "method": "GET", "url": "http://api.example.com/x"},
            headers={"X-Vault-Bot-Key": key_a["key"]},
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid_proxy_request")

        # Revoked key stops authenticating immediately.
        status, revoked = http_req(self.base, "DELETE", f"/api/vault/bot-keys/{key_b['id']}", headers=self.admin)
        self.assertEqual(status, 200, revoked)
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": 999},
            headers={"X-Vault-Bot-Key": key_b["key"]},
        )
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "vault_bot_auth_required")
        listing = http_req(self.base, "GET", "/api/vault/bot-keys", headers=self.admin)[1]["keys"]
        revoked_row = next(row for row in listing if row["id"] == key_b["id"])
        self.assertIsNotNone(revoked_row["revoked_at"])
        self.assertNotIn("key", revoked_row)

    def test_secret_approval_encrypts_and_never_leaks(self) -> None:
        pem = "-----BEGIN PRIVATE KEY-----\n  abc def \n-----END PRIVATE KEY-----\n"
        fields = [
            {
                "id": "sec",
                "label": "Private Key",
                "type": "secret",
                "required": True,
                "vault_name": "pem-key",
                "vault_kind": "token",
                "service_hint": "api.example.com",
            }
        ]
        approval = self.create_approval(fields, title="secret please")
        self.assertEqual(approval["fields"][0]["vault_name"], "pem-key")
        self.assertEqual(approval["fields"][0]["vault_kind"], "token")
        self.assertEqual(approval["fields"][0]["service_hint"], "api.example.com")
        self.assertNotIn("default", approval["fields"][0])
        self.assertNotIn('"hint"', json.dumps(approval))
        approval_id = approval["id"]

        # Server-side validation rejects defaults and missing vault_name.
        bad_fields = [
            [{"id": "sec", "label": "Key", "type": "secret", "vault_name": "x-secret", "default": "abc"}],
            [{"id": "sec", "label": "Key", "type": "secret"}],
            [{"id": "sec", "label": "Key", "type": "secret", "vault_name": "x-secret", "vault_kind": "bogus"}],
        ]
        for bad in bad_fields:
            status, payload = http_req(
                self.base,
                "POST",
                "/api/approvals",
                {"requester_id": self.bot_a, "title": "bad", "summary": "bad", "fields": bad},
            )
            self.assertEqual(status, 400, payload)
            self.assertEqual(payload["error"], "invalid_fields")

        # MCP tools/list registers both vault tools and secret field type.
        status, mcp = http_req(
            self.base,
            "POST",
            f"/mcp?peer={self.bot_a}",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
        self.assertEqual(status, 200, mcp)
        tools = {tool["name"]: tool for tool in mcp["result"]["tools"]}
        self.assertIn("vault_proxy_fetch", tools)
        self.assertIn("request_vault_lease", tools)
        request_approval_schema = tools["request_approval"]["inputSchema"]["properties"]["fields"]["items"]["properties"]
        self.assertIn("secret", request_approval_schema["type"]["enum"])
        self.assertIn("vault_name", request_approval_schema)
        self.assertIn("vault_kind", request_approval_schema)
        self.assertIn("service_hint", request_approval_schema)

        # Legacy client (no secret_capable) must upgrade.
        status, payload = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {"decision": "approved", "decided_by": self.human, "answers": {"sec": pem}},
            headers=self.admin,
        )
        self.assertEqual(status, 400, payload)
        self.assertEqual(payload["error"], "client_upgrade_required")

        # HUB_TOKEN + decided_by=dashboard is not human vault auth.
        status, payload = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {"decision": "approved", "decided_by": "dashboard", "secret_capable": True, "answers": {"sec": pem}},
        )
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload["error"], "vault_human_auth_required")

        status, decided = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {"decision": "approved", "decided_by": self.human, "secret_capable": True, "answers": {"sec": pem}},
            headers=self.admin,
        )
        self.assertEqual(status, 200, decided)
        answers = decided["approval"]["answers"]
        self.assertEqual(answers["sec"]["vault_ref"], "vault://pem-key")
        self.assertTrue(answers["sec"]["stored"])
        self.assertIsInstance(answers["sec"]["entry_id"], int)
        self.assertNotIn("hint", answers["sec"])
        self.assertNotIn(pem, json.dumps(decided))

        # Stored answers_json has no plaintext and no hint.
        row = self.sqlite_all("SELECT answers_json FROM human_approvals WHERE id = ?", (approval_id,))[0]
        self.assertNotIn("BEGIN PRIVATE KEY", row["answers_json"])
        self.assertNotIn("hint", row["answers_json"])
        self.assertIn("vault://pem-key", row["answers_json"])

        # The value lives encrypted in the vault; hint only on admin listing.
        status, entries = http_req(self.base, "GET", "/api/vault/entries", headers=self.admin)
        self.assertEqual(len(entries["entries"]), 1)
        entry = entries["entries"][0]
        self.assertEqual(entry["name"], "pem-key")
        self.assertEqual(entry["kind"], "token")
        self.assertEqual(entry["service_hint"], "api.example.com")
        self.assertEqual(entry["hint"], HINT_MASK + pem[-4:])
        self.assertEqual(entry["allowed_bots"], [])
        self.assertFalse(entry["allow_lease"])
        self.assertEqual(entry["source_approval_id"], approval_id)
        stored_ct = self.sqlite_all("SELECT ciphertext_b64 FROM secret_vault_entries WHERE id = ?", (entry["id"],))[0]["ciphertext_b64"]
        self.assertNotIn("BEGIN PRIVATE KEY", stored_ct)

        # No endpoint leaks plaintext or a hint key.
        for method, path in (
            ("GET", "/api/approvals?status=all"),
            ("GET", "/api/snapshot"),
            ("GET", "/api/inbox"),
            ("GET", "/api/messages?limit=200"),
            ("GET", "/api/hubbot/internal/context"),
        ):
            status, payload = http_req(self.base, method, path)
            self.assertEqual(status, 200, (path, payload))
            raw = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("BEGIN PRIVATE KEY", raw, path)
            self.assertNotIn("abc def", raw, path)
            self.assertNotIn('"hint"', raw, path)

        messages = http_req(self.base, "GET", "/api/messages?limit=200")[1]["messages"]
        reply = next(m for m in messages if f"승인 완료 #{approval_id}" in m["text"])
        self.assertIn("🔒 볼트 저장됨 (vault://pem-key)", reply["text"])
        self.assertNotIn("BEGIN PRIVATE KEY", reply["text"])
        self.assertNotIn('"hint"', reply["text"])

        # Duplicate vault_name on a second approval rolls back and preserves original.
        status, dup_approval = http_req(
            self.base,
            "POST",
            "/api/approvals",
            {
                "requester_id": self.bot_a,
                "title": "secret dup",
                "summary": "dup",
                "fields": [
                    {
                        "id": "sec",
                        "label": "Other",
                        "type": "secret",
                        "vault_name": "pem-key",
                        "vault_kind": "api_key",
                    }
                ],
            },
        )
        self.assertEqual(status, 201, dup_approval)
        dup_id = dup_approval["approval"]["id"]
        status, conflict = http_req(
            self.base,
            "POST",
            f"/api/approvals/{dup_id}/decide",
            {
                "decision": "approved",
                "decided_by": self.human,
                "secret_capable": True,
                "answers": {"sec": "different-secret-value-1234567890"},
            },
            headers=self.admin,
        )
        self.assertEqual(status, 409, conflict)
        self.assertEqual(conflict["error"], "vault_entry_exists")
        dup_row = self.sqlite_all("SELECT status FROM human_approvals WHERE id = ?", (dup_id,))[0]
        self.assertEqual(dup_row["status"], "pending")
        self.assertEqual(len(http_req(self.base, "GET", "/api/vault/entries", headers=self.admin)[1]["entries"]), 1)

        # Original multi-line PEM value survived intact and round-trips via a lease.
        status, patched = http_req(
            self.base,
            "PATCH",
            f"/api/vault/entries/{entry['id']}",
            {"allowed_bots": [self.bot_a], "allow_lease": True},
            headers=self.admin,
        )
        self.assertEqual(status, 200, patched)
        bot_key = self.create_bot_key(self.bot_a)["key"]
        lease_id = self.request_and_approve_lease(bot_key, entry_name="pem-key", reason="verify pem")
        status, redeemed = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_id},
            headers={"X-Vault-Bot-Key": bot_key},
        )
        self.assertEqual(status, 200, redeemed)
        self.assertEqual(redeemed["value"], pem)

    def test_lease_lifecycle_invalidation_and_projection(self) -> None:
        secret = "lease-secret-1234567890"
        entry = self.create_entry(
            {
                "name": "svc-key",
                "value": secret,
                "allowed_bots": [self.bot_a],
                "allow_lease": True,
                "service_hint": "api.example.com",
            }
        )
        key_a = self.create_bot_key(self.bot_a)["key"]

        # Validation and ACL gates.
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": "svc-key", "reason": "x", "ttl_seconds": 59},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 400, payload)
        self.assertEqual(payload["error"], "invalid_lease_request")
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": "svc-key", "reason": "", "ttl_seconds": 120},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 400, payload)
        self.create_entry({"name": "no-lease", "allow_lease": False, "allowed_bots": [self.bot_a]})
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": "no-lease", "reason": "nope"},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload["error"], "vault_access_denied")

        # Request -> projection -> human approval -> one-time redeem.
        status, requested = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": "svc-key", "reason": "need deploy", "ttl_seconds": 120},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 201, requested)
        approval = requested["approval"]
        self.assertEqual(
            approval["vault_lease"],
            {"entry_name": "svc-key", "bot_id": self.bot_a, "ttl_seconds": 120, "reason": "need deploy"},
        )
        self.assertNotIn(secret, json.dumps(approval))
        approval_id = approval["id"]

        # Projection surfaces in approvals/snapshot/CEO inbox/internal context.
        for path in ("/api/approvals?status=pending", "/api/snapshot", "/api/inbox"):
            status, payload = http_req(self.base, "GET", path)
            self.assertEqual(status, 200, path)
            row = next(item for item in payload["approvals"] if item.get("id") == approval_id) if path.startswith("/api/approvals") else None
            if path == "/api/snapshot":
                row = next(item for item in payload["approvals"] if item["id"] == approval_id)
            if path == "/api/inbox":
                row = next(item for item in payload["decide"] if item.get("id") == approval_id and item.get("key") == f"approval:{approval_id}")
            self.assertIsNotNone(row, path)
            self.assertEqual(row["vault_lease"]["entry_name"], "svc-key")
            self.assertEqual(row["vault_lease"]["bot_id"], self.bot_a)
            self.assertNotIn(secret, json.dumps(payload))

        status, context = http_req(self.base, "GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200)
        ctx_card = next(item for item in context["pending_approvals"] if item["id"] == approval_id)
        self.assertTrue(ctx_card.get("vault_lease_restricted"))
        self.assertEqual(ctx_card["vault_lease"]["entry_name"], "svc-key")
        self.assertNotIn(secret, json.dumps(context))

        # Bot-only decision (HUB_TOKEN + decided_by dashboard) is 403.
        status, denied = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {"decision": "approved", "decided_by": "dashboard"},
        )
        self.assertEqual(status, 403, denied)
        self.assertEqual(denied["error"], "vault_human_auth_required")

        status, decided = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {"decision": "approved", "decided_by": self.human},
            headers=self.admin,
        )
        self.assertEqual(status, 200, decided)
        reply_text = next(
            m["text"] for m in http_req(self.base, "GET", "/api/messages?limit=200")[1]["messages"]
            if m["id"] == decided["message_id"]
        )
        self.assertIn("lease_id:", reply_text)
        self.assertIn("expires_at:", reply_text)
        self.assertNotIn(secret, reply_text)

        leases = http_req(self.base, "GET", "/api/vault/leases", headers=self.admin)[1]["leases"]
        lease = next(row for row in leases if row["approval_id"] == approval_id)
        self.assertEqual(lease["bot_id"], self.bot_a)
        self.assertEqual(lease["entry_id"], entry["id"])
        self.assertIsNone(lease["redeemed_at"])
        self.assertIsNone(lease["revoked_at"])

        status, redeemed = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease["id"]},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 200, redeemed)
        self.assertEqual(redeemed["value"], secret)
        self.assertEqual(redeemed["entry_name"], "svc-key")
        self.assertEqual(redeemed["kind"], "api_key")
        self.assertIsNone(redeemed["username"])
        self.assertEqual(redeemed["expires_at"], lease["expires_at"])

        # Second redeem fails 410.
        status, second = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease["id"]},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 410, second)
        self.assertEqual(second["error"], "vault_lease_gone")

        # Spoofed ?peer cannot redeem another bot's lease; human revocation works.
        lease_spoof = self.request_and_approve_lease(key_a, reason="spoof check", ttl=60)
        key_b = self.create_bot_key(self.bot_b)["key"]
        status, spoof = http_req(
            self.base,
            "POST",
            f"/api/vault/lease/redeem?peer={self.bot_a}",
            {"lease_id": lease_spoof},
            headers={"X-Vault-Bot-Key": key_b, "X-Peer-Id": self.bot_a},
        )
        self.assertEqual(status, 404, spoof)
        self.assertEqual(spoof["error"], "vault_lease_not_found")
        status, revoked = http_req(
            self.base,
            "POST",
            f"/api/vault/leases/{lease_spoof}/revoke",
            {},
            headers=self.admin,
        )
        self.assertEqual(status, 200, revoked)
        status, gone = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_spoof},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 410, gone)
        status, again = http_req(
            self.base,
            "POST",
            f"/api/vault/leases/{lease_spoof}/revoke",
            {},
            headers=self.admin,
        )
        self.assertEqual(status, 409, again)

        # Rotation invalidates unredeemed leases.
        lease_rotate = self.request_and_approve_lease(key_a, reason="rotation", ttl=60)
        status, patched = http_req(
            self.base,
            "PATCH",
            f"/api/vault/entries/{entry['id']}",
            {"value": "rotated-secret-1234567890"},
            headers=self.admin,
        )
        self.assertEqual(status, 200, patched)
        status, gone = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_rotate},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 410, gone)
        leases_now = http_req(self.base, "GET", "/api/vault/leases", headers=self.admin)[1]["leases"]
        self.assertIsNotNone(next(row for row in leases_now if row["id"] == lease_rotate)["revoked_at"])

        # ACL removal invalidates unredeemed leases.
        lease_acl = self.request_and_approve_lease(key_a, reason="acl", ttl=60)
        status, patched = http_req(
            self.base,
            "PATCH",
            f"/api/vault/entries/{entry['id']}",
            {"allowed_bots": []},
            headers=self.admin,
        )
        self.assertEqual(status, 200, patched)
        status, gone = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_acl},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 410, gone)
        status, patched = http_req(
            self.base,
            "PATCH",
            f"/api/vault/entries/{entry['id']}",
            {"allowed_bots": [self.bot_a]},
            headers=self.admin,
        )
        self.assertEqual(status, 200, patched)

        # Bot-key revoke invalidates unredeemed leases.
        lease_key = self.request_and_approve_lease(key_a, reason="key revoke", ttl=60)
        bot_keys = http_req(self.base, "GET", "/api/vault/bot-keys", headers=self.admin)[1]["keys"]
        key_a_row = next(row for row in bot_keys if row["bot_id"] == self.bot_a and row["revoked_at"] is None)
        status, revoked_key = http_req(
            self.base,
            "DELETE",
            f"/api/vault/bot-keys/{key_a_row['id']}",
            headers=self.admin,
        )
        self.assertEqual(status, 200, revoked_key)
        status, denied_key = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_key},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 401, denied_key)
        leases_now = http_req(self.base, "GET", "/api/vault/leases", headers=self.admin)[1]["leases"]
        self.assertIsNotNone(next(row for row in leases_now if row["id"] == lease_key)["revoked_at"])
        key_a2 = self.create_bot_key(self.bot_a, "second")["key"]

        # Expiry -> 410 even before any revoke.
        lease_expired = self.request_and_approve_lease(key_a2, reason="expiry", ttl=60)
        self.sqlite_exec(
            "UPDATE secret_vault_leases SET expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00.000Z", lease_expired),
        )
        status, expired = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_expired},
            headers={"X-Vault-Bot-Key": key_a2},
        )
        self.assertEqual(status, 410, expired)

        # Entry delete invalidates unredeemed leases.
        lease_delete = self.request_and_approve_lease(key_a2, reason="delete", ttl=60)
        status, deleted = http_req(
            self.base,
            "DELETE",
            f"/api/vault/entries/{entry['id']}",
            headers=self.admin,
        )
        self.assertEqual(status, 200, deleted)
        status, gone = http_req(
            self.base,
            "POST",
            "/api/vault/lease/redeem",
            {"lease_id": lease_delete},
            headers={"X-Vault-Bot-Key": key_a2},
        )
        self.assertEqual(status, 410, gone)

        audit = http_req(self.base, "GET", "/api/vault/audit?limit=200", headers=self.admin)[1]["audit"]
        actions = {item["action"] for item in audit}
        for expected in ("lease_request", "lease_granted", "lease_redeem", "lease_revoke"):
            self.assertIn(expected, actions)
        self.assertNotIn(secret, json.dumps(audit))

    def test_tier3_compaction_preserves_vault_lease_projection(self) -> None:
        self.create_entry(
            {
                "name": "compact-entry",
                "allowed_bots": [self.bot_a],
                "allow_lease": True,
                "allow_proxy": False,
            }
        )
        key_a = self.create_bot_key(self.bot_a)["key"]

        # 19 huge pending cards + the lease card => over the 14KB pending-approval
        # budget through the Tier 3 hard floor.
        big_fields = [
            {
                "id": f"field_{i:02d}_" + "a" * 32,
                "label": f"Label {i} " + "b" * 80,
                "type": "text",
                "required": True,
                "placeholder": "p" * 160,
                "description": "d" * 240,
            }
            for i in range(12)
        ]
        for index in range(19):
            status, payload = http_req(
                self.base,
                "POST",
                "/api/approvals",
                {
                    "requester_id": self.bot_a,
                    "title": f"Big card {index} " + "t" * 100,
                    "summary": "s" * 240,
                    "fields": big_fields,
                },
            )
            self.assertEqual(status, 201, payload)

        status, lease_req = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": "compact-entry", "reason": "need compact", "ttl_seconds": 120},
            headers={"X-Vault-Bot-Key": key_a},
        )
        self.assertEqual(status, 201, lease_req)
        lease_approval_id = lease_req["approval"]["id"]

        status, context = http_req(self.base, "GET", "/api/hubbot/internal/context", timeout=15)
        self.assertEqual(status, 200)
        pending = context["pending_approvals"]
        self.assertEqual(len(pending), 20)
        lease_card = next(item for item in pending if item["id"] == lease_approval_id)
        self.assertTrue(lease_card.get("vault_lease_restricted"))
        self.assertEqual(lease_card["vault_lease"]["entry_name"], "compact-entry")
        self.assertEqual(lease_card["vault_lease"]["reason"], "need compact")
        self.assertNotIn("lease-secret-1234567890", json.dumps(context))
        # Tier 3 hard floor was reached for the oversized cards.
        self.assertTrue(any("requester_id" not in item for item in pending))
        self.assertTrue(context.get("context_truncated"))


class FailClosedPreconditionTests(unittest.TestCase):
    def _assert_unconfigured(self, **env_kwargs) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = launch_broker(Path(tmp).resolve(), **env_kwargs)
            try:
                base = broker["base"]
                status, payload = http_req(
                    base, "GET", "/api/vault/status", headers={"X-Vault-Admin-Token": ADMIN}
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_unconfigured")
                status, payload = http_req(
                    base, "GET", "/api/vault/entries", headers={"X-Vault-Admin-Token": ADMIN}
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_unconfigured")
                status, payload = http_req(
                    base,
                    "POST",
                    "/api/vault/proxy-fetch",
                    {"vault_entry": "x", "method": "GET", "url": "https://api.example.com/x"},
                    headers={"X-Vault-Bot-Key": "vbt_" + "0" * 64},
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_unconfigured")
            finally:
                stop_broker(broker)

    def test_fail_closed_preconditions(self) -> None:
        cases = {
            "missing_hub_token": {"hub_token": None, "admin": ADMIN, "master": MASTER},
            "missing_admin_key": {"hub_token": TOKEN, "admin": None, "master": MASTER},
            "short_admin_key": {"hub_token": TOKEN, "admin": "short", "master": MASTER},
            "admin_equals_hub_token": {"hub_token": TOKEN, "admin": TOKEN, "master": MASTER},
            "admin_equals_master_key": {"hub_token": TOKEN, "admin": MASTER, "master": MASTER},
            "invalid_master_key_format": {"hub_token": TOKEN, "admin": ADMIN, "master": "not-valid"},
        }
        for name, kwargs in cases.items():
            with self.subTest(name=name):
                self._assert_unconfigured(**kwargs)

    def test_secret_and_lease_approval_fail_closed_when_unconfigured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = launch_broker(Path(tmp).resolve(), hub_token=TOKEN, admin=None, master=MASTER)
            try:
                base = broker["base"]
                db_path = broker["db_path"]
                human = create_peer(base, "Owner", "human")
                bot = create_peer(base, "BotA", "bot")
                status, secret_approval = http_req(
                    base,
                    "POST",
                    "/api/approvals",
                    {
                        "requester_id": bot,
                        "title": "secret card",
                        "summary": "s",
                        "fields": [
                            {
                                "id": "sec",
                                "label": "Key",
                                "type": "secret",
                                "vault_name": "secret-card-key",
                            }
                        ],
                    },
                )
                self.assertEqual(status, 201, secret_approval)
                status, payload = http_req(
                    base,
                    "POST",
                    f"/api/approvals/{secret_approval['approval']['id']}/decide",
                    {
                        "decision": "approved",
                        "decided_by": human,
                        "secret_capable": True,
                        "answers": {"sec": "secret-value-1234567890"},
                    },
                    headers={"X-Vault-Admin-Token": ADMIN},
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_unconfigured")

                # Lease meta projection also fails closed on decision.
                status, plain = http_req(
                    base,
                    "POST",
                    "/api/approvals",
                    {"requester_id": bot, "title": "lease card", "summary": "lease"},
                )
                self.assertEqual(status, 201, plain)
                lease_id = plain["approval"]["id"]
                con = sqlite3.connect(db_path)
                try:
                    con.execute(
                        "UPDATE human_approvals SET vault_lease_meta_json = ? WHERE id = ?",
                        (
                            json.dumps(
                                {
                                    "entry_id": 1,
                                    "entry_name": "some-entry",
                                    "bot_id": bot,
                                    "ttl_seconds": 180,
                                    "reason": "need it",
                                }
                            ),
                            lease_id,
                        ),
                    )
                    con.commit()
                finally:
                    con.close()
                status, payload = http_req(
                    base,
                    "POST",
                    f"/api/approvals/{lease_id}/decide",
                    {"decision": "approved", "decided_by": human},
                    headers={"X-Vault-Admin-Token": ADMIN},
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_unconfigured")
            finally:
                stop_broker(broker)

    def test_fingerprint_mismatch_when_entries_exist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            broker = launch_broker(root, hub_token=TOKEN, admin=ADMIN, master="a" * 64)
            try:
                status, payload = http_req(
                    broker["base"],
                    "POST",
                    "/api/vault/entries",
                    {
                        "name": "persisted-key",
                        "label": "Persisted",
                        "kind": "api_key",
                        "service_hint": "api.example.com",
                        "value": "persisted-secret-1234567890",
                        "allowed_bots": [],
                    },
                    headers={"X-Vault-Admin-Token": ADMIN},
                )
                self.assertEqual(status, 201, payload)
            finally:
                stop_broker(broker)

            broker2 = launch_broker(root, hub_token=TOKEN, admin=ADMIN, master="b" * 64)
            try:
                status, payload = http_req(
                    broker2["base"],
                    "GET",
                    "/api/vault/entries",
                    headers={"X-Vault-Admin-Token": ADMIN},
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_key_mismatch")
                status, payload = http_req(
                    broker2["base"],
                    "GET",
                    "/api/vault/status",
                    headers={"X-Vault-Admin-Token": ADMIN},
                )
                self.assertEqual(status, 503, payload)
                self.assertEqual(payload["error"], "vault_key_mismatch")
            finally:
                stop_broker(broker2)


class RateLimitAndAuthIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.broker = launch_broker(self.root)
        self.base = self.broker["base"]
        self.db_path = self.broker["db_path"]
        self.human = create_peer(self.base, "Owner", "human")
        self.bot = create_peer(self.base, "BotA", "bot")

    def tearDown(self) -> None:
        stop_broker(self.broker)
        self.tmp.cleanup()

    def test_per_source_ip_unlock_and_admin_token_rate_limit(self) -> None:
        ip_one = "203.0.113.10"
        for _ in range(5):
            status, payload = http_req(
                self.base,
                "POST",
                "/api/vault/unlock",
                {"admin_key": "wrong-admin-key-0000"},
                headers={"X-Forwarded-For": ip_one},
            )
            self.assertEqual(status, 403, payload)
        # Sixth attempt from the same source IP is rate-limited, even correct key.
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/unlock",
            {"admin_key": ADMIN},
            headers={"X-Forwarded-For": ip_one},
        )
        self.assertEqual(status, 429, payload)
        self.assertEqual(payload["error"], "rate_limited")

        # Another source IP is unaffected (human is not locked out globally).
        status, payload = http_req(
            self.base,
            "POST",
            "/api/vault/unlock",
            {"admin_key": ADMIN},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        self.assertEqual(status, 200, payload)

        # Same per-IP limiter applies to direct admin-token header failures.
        ip_two = "198.51.100.7"
        for _ in range(5):
            status, payload = http_req(
                self.base,
                "GET",
                "/api/vault/entries",
                headers={"X-Vault-Admin-Token": "wrong-admin-token-0000", "X-Forwarded-For": ip_two},
            )
            self.assertEqual(status, 403, payload)
        status, payload = http_req(
            self.base,
            "GET",
            "/api/vault/entries",
            headers={"X-Vault-Admin-Token": ADMIN, "X-Forwarded-For": ip_two},
        )
        self.assertEqual(status, 429, payload)
        self.assertEqual(payload["error"], "rate_limited")

    def test_forged_leftmost_x_forwarded_for_cannot_evade_unlock_rate_limit(self) -> None:
        # Loopback reverse-proxy trust must key on the rightmost (proxy-appended)
        # hop. Rotating the client-forged leftmost entry cannot reset the bucket.
        fixed_proxy_hop = "203.0.113.55"
        for i in range(5):
            status, payload = http_req(
                self.base,
                "POST",
                "/api/vault/unlock",
                {"admin_key": "wrong-admin-key-0000"},
                headers={"X-Forwarded-For": f"198.51.100.{i + 1}, {fixed_proxy_hop}"},
            )
            self.assertEqual(status, 403, payload)
        for i in range(3):
            status, payload = http_req(
                self.base,
                "POST",
                "/api/vault/unlock",
                {"admin_key": ADMIN},
                headers={"X-Forwarded-For": f"192.0.2.{i + 1}, {fixed_proxy_hop}"},
            )
            self.assertEqual(status, 429, payload)
            self.assertEqual(payload["error"], "rate_limited")

        # Rotating CF-Connecting-IP / X-Real-IP headers while the bucket is locked
        # is equally ineffective: those headers are never trusted.
        for i in range(3):
            status, payload = http_req(
                self.base,
                "POST",
                "/api/vault/unlock",
                {"admin_key": ADMIN},
                headers={
                    "X-Forwarded-For": fixed_proxy_hop,
                    "CF-Connecting-IP": f"198.51.100.{200 + i}",
                    "X-Real-IP": f"192.0.2.{200 + i}",
                },
            )
            self.assertEqual(status, 429, payload)
            self.assertEqual(payload["error"], "rate_limited")

    def test_bot_hub_token_and_dashboard_decided_by_cannot_touch_vault_cards(self) -> None:
        # Vault CRUD / key management rejected for HUB_TOKEN only.
        for method, path, body in (
            ("GET", "/api/vault/entries", None),
            ("POST", "/api/vault/entries", {"name": "x-key", "label": "X", "kind": "api_key", "value": "secret-1234567890"}),
            ("GET", "/api/vault/bot-keys", None),
            ("POST", "/api/vault/bot-keys", {"bot_id": self.bot, "label": "x"}),
            ("GET", "/api/vault/leases", None),
            ("GET", "/api/vault/audit", None),
        ):
            status, payload = http_req(self.base, method, path, body)
            self.assertEqual(status, 403, (method, path, payload))
            self.assertEqual(payload["error"], "vault_human_auth_required")

        status, approval = http_req(
            self.base,
            "POST",
            "/api/approvals",
            {
                "requester_id": self.bot,
                "title": "secret card",
                "summary": "s",
                "fields": [
                    {
                        "id": "sec",
                        "label": "Key",
                        "type": "secret",
                        "vault_name": "isolated-key",
                    }
                ],
            },
        )
        self.assertEqual(status, 201, approval)
        approval_id = approval["approval"]["id"]
        status, payload = http_req(
            self.base,
            "POST",
            f"/api/approvals/{approval_id}/decide",
            {
                "decision": "approved",
                "decided_by": "dashboard",
                "secret_capable": True,
                "answers": {"sec": "secret-value-1234567890"},
            },
        )
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload["error"], "vault_human_auth_required")

        # Lease approval card: bot holding HUB_TOKEN + decided_by=dashboard is 403.
        key = http_req(
            self.base, "POST", "/api/vault/bot-keys", {"bot_id": self.bot, "label": "k"}, headers={"X-Vault-Admin-Token": ADMIN}
        )[1]["key"]
        http_req(
            self.base,
            "POST",
            "/api/vault/entries",
            {
                "name": "lease-card-entry",
                "label": "L",
                "kind": "api_key",
                "service_hint": "api.example.com",
                "value": "lease-card-secret-1234567890",
                "allowed_bots": [self.bot],
                "allow_lease": True,
            },
            headers={"X-Vault-Admin-Token": ADMIN},
        )
        status, lease_req = http_req(
            self.base,
            "POST",
            "/api/vault/lease-request",
            {"entry_name": "lease-card-entry", "reason": "need it"},
            headers={"X-Vault-Bot-Key": key},
        )
        self.assertEqual(status, 201, lease_req)
        status, payload = http_req(
            self.base,
            "POST",
            f"/api/approvals/{lease_req['approval']['id']}/decide",
            {"decision": "approved", "decided_by": "dashboard"},
        )
        self.assertEqual(status, 403, payload)
        self.assertEqual(payload["error"], "vault_human_auth_required")


class AdminKeyWebSetupTests(unittest.TestCase):
    def test_setup_validation_scrypt_unlock_change_and_secret_survival(self) -> None:
        new_key_1 = "web-setup-admin-key-alpha-123456"
        new_key_2 = "web-rotated-admin-key-beta-654321"
        secret_val = "sk_live_survives_admin_rotation_999"
        result = run_bun_json(
            """
const dir = mkdtempSync(join(tmpdir(), "vault-admin-setup-"));
const db = makeDb();
const envNoAdmin = {
  CLAUDE_PEERS_HUB_TOKEN: %s,
  CLAUDE_PEERS_VAULT_MASTER_KEY: %s,
};
let currentIp = "203.0.113.50";
const calls = [];
const vault = V.createVaultModule({
  db,
  env: envNoAdmin,
  dbDir: dir,
  getRequestIp: () => currentIp,
  resolveTargetFn: async (raw) => ({ url: new URL(raw), address: "93.184.216.34", family: 4 }),
  transport: async (req) => {
    calls.push(req.headers.Authorization);
    return { status: 200, headers: { "content-type": "application/json" }, body: Buffer.from("ok") };
  },
});

async function callRoute(method, path, body, headers = {}) {
  const url = new URL("http://hub.local" + path);
  const h = { ...headers };
  let payload = undefined;
  if (body !== undefined) {
    h["content-type"] = "application/json";
    payload = typeof body === "string" ? body : JSON.stringify(body);
  }
  const req = new Request(url, { method, headers: h, body: payload });
  const res = await vault.handleRoute(req, url, path, method);
  return { status: res.status, body: await res.json() };
}

// 1. Initial status when source === "none" (non-mutating, no 503).
const st0 = await callRoute("GET", "/api/vault/admin-key/status");
// Existing /api/vault/status stays 503 vault_unconfigured.
const legacyStatus0 = await callRoute("GET", "/api/vault/status");
// Unlock returns 503 with admin_key_source: "none".
const unlock0 = await callRoute("POST", "/api/vault/unlock", { admin_key: "anything-1234567890" });

// 2. Validation failures on /setup.
const vShort = await callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: "short" });
const vLong = await callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: "x".repeat(513) });
const vMismatch = await callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: %s, confirm_admin_key: "different-key-123456" });
const vHub = await callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: %s });
const vMaster = await callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: %s });
const vTooBig = await callRoute("POST", "/api/vault/admin-key/setup", JSON.stringify({ new_admin_key: %s, pad: "a".repeat(5000) }));

// 3. Concurrent setup: exactly one wins, other gets 409.
const [setupA, setupB] = await Promise.all([
  callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: %s, confirm_admin_key: %s }),
  callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: "concurrent-loser-key-1234567890", confirm_admin_key: "concurrent-loser-key-1234567890" }),
]);
const setupWinner = setupA.status === 201 ? setupA : setupB;
const setupLoser = setupA.status === 201 ? setupB : setupA;
const winningKey = setupA.status === 201 ? %s : "concurrent-loser-key-1234567890";

// Duplicate setup fails 409.
const dupSetup = await callRoute("POST", "/api/vault/admin-key/setup", { new_admin_key: "another-key-1234567890" });

// DB row checks: scrypt params, 16-byte salt, 64-byte hash, no plaintext.
const dbRow = db.query("SELECT * FROM secret_vault_admin_keys").get();
const stAfterSetup = await callRoute("GET", "/api/vault/admin-key/status");

// Create secret entry + bot key under initial session.
const oldSession = setupWinner.body.token;
const createdEntry = await callRoute("POST", "/api/vault/entries", {
  name: "keep-secret",
  label: "Keep",
  kind: "api_key",
  service_hint: "api.example.com",
  value: %s,
  allowed_bots: ["bot-a"],
  allow_proxy: true,
}, { "X-Vault-Admin-Token": oldSession });
const botKeyRes = await callRoute("POST", "/api/vault/bot-keys", {
  bot_id: "bot-a",
  label: "k",
}, { "X-Vault-Admin-Token": oldSession });

// Raw DB admin key works on X-Vault-Admin-Token and /unlock.
const rawHeaderOk = await callRoute("GET", "/api/vault/status", undefined, { "X-Vault-Admin-Token": winningKey });
const unlockOk = await callRoute("POST", "/api/vault/unlock", { admin_key: winningKey });
const unlockWrong = await callRoute("POST", "/api/vault/unlock", { admin_key: "wrong-admin-key-12345" });

// Change validations.
const chgWrong = await callRoute("POST", "/api/vault/admin-key/change", {
  current_admin_key: "wrong-current-key-1234",
  new_admin_key: %s,
  confirm_admin_key: %s,
});
const chgSame = await callRoute("POST", "/api/vault/admin-key/change", {
  current_admin_key: winningKey,
  new_admin_key: winningKey,
  confirm_admin_key: winningKey,
});

// Valid change invalidates old sessions and old key, returns fresh session.
const chgOk = await callRoute("POST", "/api/vault/admin-key/change", {
  current_admin_key: winningKey,
  new_admin_key: %s,
  confirm_admin_key: %s,
});
const oldSessionAfter = await callRoute("GET", "/api/vault/entries", undefined, { "X-Vault-Admin-Token": oldSession });
const oldKeyAfter = await callRoute("POST", "/api/vault/unlock", { admin_key: winningKey });
const newSessionAfter = await callRoute("GET", "/api/vault/entries", undefined, { "X-Vault-Admin-Token": chgOk.body.token });
const newKeyUnlock = await callRoute("POST", "/api/vault/unlock", { admin_key: %s });

// Existing encrypted secret is STILL decryptable via proxy-fetch after admin key change!
const proxyAfter = await callRoute("POST", "/api/vault/proxy-fetch", {
  vault_entry: "keep-secret",
  method: "GET",
  url: "https://api.example.com/ping",
}, { "X-Vault-Bot-Key": botKeyRes.body.key });

const auditRows = db.query("SELECT action, detail FROM secret_vault_audit ORDER BY id").all();

// Rate-limit on wrong current_admin_key in /change (uses separate IP to test cleanly).
currentIp = "203.0.113.99";
const chgFails = [];
for (let i = 0; i < 5; i++) {
  chgFails.push((await callRoute("POST", "/api/vault/admin-key/change", {
    current_admin_key: "wrong-key-brute-force",
    new_admin_key: "never-used-key-1234567890",
  })).status);
}
const chgRateLimited = await callRoute("POST", "/api/vault/admin-key/change", {
  current_admin_key: %s,
  new_admin_key: "never-used-key-1234567890",
});

// Env precedence: env wins even when DB row exists.
const envOverride = {
  CLAUDE_PEERS_HUB_TOKEN: %s,
  CLAUDE_PEERS_VAULT_ADMIN_KEY: "env-override-admin-key-12345",
  CLAUDE_PEERS_VAULT_MASTER_KEY: %s,
};
const vaultEnv = V.createVaultModule({ db, env: envOverride, dbDir: dir });
async function callEnv(method, path, body) {
  const url = new URL("http://hub.local" + path);
  const req = new Request(url, {
    method,
    headers: body ? { "content-type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const res = await vaultEnv.handleRoute(req, url, path, method);
  return { status: res.status, body: await res.json() };
}
const envStatus = await callEnv("GET", "/api/vault/admin-key/status");
const envSetup = await callEnv("POST", "/api/vault/admin-key/setup", { new_admin_key: "should-be-blocked-12345" });
const envChange = await callEnv("POST", "/api/vault/admin-key/change", { current_admin_key: %s, new_admin_key: "should-be-blocked-12345" });
const envUnlockDbKey = await callEnv("POST", "/api/vault/unlock", { admin_key: %s });
const envUnlockEnvKey = await callEnv("POST", "/api/vault/unlock", { admin_key: "env-override-admin-key-12345" });

rmSync(dir, { recursive: true, force: true });
console.log(JSON.stringify({
  st0,
  legacyStatus0,
  unlock0,
  vShort,
  vLong,
  vMismatch,
  vHub,
  vMaster,
  vTooBig,
  setupWinnerStatus: setupWinner.status,
  setupWinnerSource: setupWinner.body.source,
  setupLoser,
  dupSetup,
  dbAlgo: dbRow.algo,
  dbSaltLen: Buffer.from(dbRow.salt_b64, "base64").length,
  dbHashLen: Buffer.from(dbRow.hash_b64, "base64").length,
  dbParams: JSON.parse(dbRow.params_json),
  dbRowRaw: JSON.stringify(dbRow),
  stAfterSetup,
  createdEntryStatus: createdEntry.status,
  rawHeaderOk,
  unlockOkStatus: unlockOk.status,
  unlockWrong,
  chgWrong,
  chgSame,
  chgOkStatus: chgOk.status,
  oldSessionAfter,
  oldKeyAfter,
  newSessionAfterStatus: newSessionAfter.status,
  newKeyUnlockStatus: newKeyUnlock.status,
  proxyAfter,
  proxyAuthHeader: calls[0],
  auditRows,
  chgFails,
  chgRateLimited,
  envStatus,
  envSetup,
  envChange,
  envUnlockDbKey,
  envUnlockEnvKey,
  saltHashLeaked: JSON.stringify(stAfterSetup).includes(dbRow.salt_b64) || JSON.stringify(stAfterSetup).includes(dbRow.hash_b64),
}));
""" % (
                json.dumps(TOKEN),
                json.dumps(MASTER),
                json.dumps(new_key_1),
                json.dumps(TOKEN),
                json.dumps(MASTER),
                json.dumps(new_key_1),
                json.dumps(new_key_1),
                json.dumps(new_key_1),
                json.dumps(new_key_1),
                json.dumps(secret_val),
                json.dumps(new_key_2),
                json.dumps(new_key_2),
                json.dumps(new_key_2),
                json.dumps(new_key_2),
                json.dumps(new_key_2),
                json.dumps(new_key_2),
                json.dumps(TOKEN),
                json.dumps(MASTER),
                json.dumps(new_key_2),
                json.dumps(new_key_2),
            )
        )
        self.assertEqual(result["st0"]["status"], 200)
        self.assertEqual(result["st0"]["body"]["source"], "none")
        self.assertFalse(result["st0"]["body"]["configured"])
        self.assertTrue(result["st0"]["body"]["can_setup"])
        self.assertFalse(result["st0"]["body"]["can_change"])
        self.assertEqual(result["st0"]["body"]["master_key_state"], "ready")
        self.assertTrue(result["st0"]["body"]["hub_token_ready"])
        self.assertEqual(result["legacyStatus0"]["status"], 503)
        self.assertEqual(result["legacyStatus0"]["body"]["error"], "vault_unconfigured")
        self.assertEqual(result["unlock0"]["status"], 503)
        self.assertEqual(result["unlock0"]["body"]["error"], "vault_unconfigured")
        self.assertEqual(result["unlock0"]["body"]["admin_key_source"], "none")

        self.assertEqual(result["vShort"]["status"], 400)
        self.assertEqual(result["vShort"]["body"]["error"], "admin_key_too_short")
        self.assertEqual(result["vLong"]["status"], 400)
        self.assertEqual(result["vLong"]["body"]["error"], "admin_key_too_long")
        self.assertEqual(result["vMismatch"]["status"], 400)
        self.assertEqual(result["vMismatch"]["body"]["error"], "admin_key_mismatch")
        self.assertEqual(result["vHub"]["status"], 400)
        self.assertEqual(result["vHub"]["body"]["error"], "admin_key_matches_hub_token")
        self.assertEqual(result["vMaster"]["status"], 400)
        self.assertEqual(result["vMaster"]["body"]["error"], "admin_key_matches_master_key")
        self.assertEqual(result["vTooBig"]["status"], 413)

        self.assertEqual(result["setupWinnerStatus"], 201)
        self.assertEqual(result["setupWinnerSource"], "db")
        self.assertEqual(result["setupLoser"]["status"], 409)
        self.assertEqual(result["setupLoser"]["body"]["error"], "vault_admin_key_already_configured")
        self.assertEqual(result["dupSetup"]["status"], 409)
        self.assertEqual(result["dupSetup"]["body"]["error"], "vault_admin_key_already_configured")

        self.assertEqual(result["dbAlgo"], "scrypt")
        self.assertEqual(result["dbSaltLen"], 16)
        self.assertEqual(result["dbHashLen"], 64)
        self.assertEqual(result["dbParams"], {"N": 16384, "r": 8, "p": 1, "keylen": 64})
        self.assertNotIn(new_key_1, result["dbRowRaw"])
        self.assertNotIn(new_key_2, result["dbRowRaw"])
        self.assertFalse(result["saltHashLeaked"])
        self.assertEqual(result["stAfterSetup"]["body"]["source"], "db")
        self.assertTrue(result["stAfterSetup"]["body"]["configured"])
        self.assertFalse(result["stAfterSetup"]["body"]["can_setup"])
        self.assertTrue(result["stAfterSetup"]["body"]["can_change"])

        self.assertEqual(result["createdEntryStatus"], 201)
        self.assertEqual(result["rawHeaderOk"]["status"], 200)
        self.assertEqual(result["unlockOkStatus"], 200)
        self.assertEqual(result["unlockWrong"]["status"], 403)
        self.assertEqual(result["unlockWrong"]["body"]["admin_key_source"], "db")

        self.assertEqual(result["chgWrong"]["status"], 403)
        self.assertEqual(result["chgWrong"]["body"]["error"], "vault_human_auth_required")
        self.assertEqual(result["chgSame"]["status"], 400)
        self.assertEqual(result["chgSame"]["body"]["error"], "same_as_current")
        self.assertEqual(result["chgOkStatus"], 200)
        self.assertEqual(result["oldSessionAfter"]["status"], 403)
        self.assertEqual(result["oldKeyAfter"]["status"], 403)
        self.assertEqual(result["newSessionAfterStatus"], 200)
        self.assertEqual(result["newKeyUnlockStatus"], 200)

        self.assertEqual(result["proxyAfter"]["status"], 200)
        self.assertEqual(result["proxyAuthHeader"], f"Bearer {secret_val}")

        actions = [row["action"] for row in result["auditRows"]]
        self.assertIn("admin_key_setup", actions)
        self.assertIn("admin_key_change", actions)
        audit_dump = json.dumps(result["auditRows"])
        self.assertNotIn(new_key_1, audit_dump)
        self.assertNotIn(new_key_2, audit_dump)
        self.assertNotIn(secret_val, audit_dump)

        self.assertEqual(result["chgFails"], [403, 403, 403, 403, 403])
        self.assertEqual(result["chgRateLimited"]["status"], 429)
        self.assertEqual(result["chgRateLimited"]["body"]["error"], "rate_limited")

        self.assertEqual(result["envStatus"]["body"]["source"], "env")
        self.assertFalse(result["envStatus"]["body"]["can_setup"])
        self.assertFalse(result["envStatus"]["body"]["can_change"])
        self.assertEqual(result["envStatus"]["body"]["reason"], "env_locked")
        self.assertEqual(result["envSetup"]["status"], 409)
        self.assertEqual(result["envSetup"]["body"]["error"], "vault_admin_key_env_locked")
        self.assertEqual(result["envChange"]["status"], 409)
        self.assertEqual(result["envChange"]["body"]["error"], "vault_admin_key_env_locked")
        self.assertEqual(result["envUnlockDbKey"]["status"], 403)
        self.assertEqual(result["envUnlockEnvKey"]["status"], 200)

    def test_status_without_vault_key_file_does_not_create_it(self) -> None:
        result = run_bun_json(
            """
const dir = mkdtempSync(join(tmpdir(), "vault-admin-nofile-"));
const db = makeDb();
const envNoAdminNoMaster = { CLAUDE_PEERS_HUB_TOKEN: %s };
const vault = V.createVaultModule({ db, env: envNoAdminNoMaster, dbDir: dir });
const url = new URL("http://hub.local/api/vault/admin-key/status");
const st = await (await vault.handleRoute(new Request(url), url, "/api/vault/admin-key/status", "GET")).json();
const keyFileAfterStatus = existsSync(join(dir, ".vault.key"));

// Setup also succeeds without creating .vault.key when entries=0.
const setupUrl = new URL("http://hub.local/api/vault/admin-key/setup");
const setupRes = await vault.handleRoute(new Request(setupUrl, {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ new_admin_key: "first-setup-key-1234567890" }),
}), setupUrl, "/api/vault/admin-key/setup", "POST");
const keyFileAfterSetup = existsSync(join(dir, ".vault.key"));

// Missing HUB_TOKEN reports hub_token_ready: false and can_setup: false.
const db2 = makeDb();
const vaultNoHub = V.createVaultModule({ db: db2, env: {}, dbDir: dir });
const stNoHub = await (await vaultNoHub.handleRoute(new Request(url), url, "/api/vault/admin-key/status", "GET")).json();

rmSync(dir, { recursive: true, force: true });
console.log(JSON.stringify({ st, keyFileAfterStatus, setupStatus: setupRes.status, keyFileAfterSetup, stNoHub }));
""" % json.dumps(TOKEN)
        )
        self.assertEqual(result["st"]["source"], "none")
        self.assertEqual(result["st"]["master_key_state"], "ready")
        self.assertTrue(result["st"]["can_setup"])
        self.assertFalse(result["keyFileAfterStatus"])
        self.assertEqual(result["setupStatus"], 201)
        self.assertFalse(result["keyFileAfterSetup"])
        self.assertFalse(result["stNoHub"]["hub_token_ready"])
        self.assertFalse(result["stNoHub"]["can_setup"])

    def test_peer_token_forbidden_on_admin_key_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broker = launch_broker(Path(tmp).resolve(), hub_token=TOKEN, admin=None, master=MASTER)
            try:
                base = broker["base"]
                bot_id = create_peer(base, "VaultPeerBot", "bot")
                status, minted = http_req(
                    base, "POST", f"/api/peers/{bot_id}/tokens", {"label": "bot-tok"}
                )
                self.assertEqual(status, 201, minted)
                peer_token = minted["token"]

                for method, path, body in (
                    ("GET", "/api/vault/admin-key/status", None),
                    ("POST", "/api/vault/admin-key/setup", {"new_admin_key": "peer-attempt-key-123456"}),
                    ("POST", "/api/vault/admin-key/change", {"current_admin_key": "a", "new_admin_key": "peer-attempt-key-123456"}),
                ):
                    st, payload = http_req(base, method, path, body, token=peer_token)
                    self.assertEqual(st, 403, (method, path, payload))
                    self.assertEqual(payload["error"], "peer_token_forbidden")
            finally:
                stop_broker(broker)


if __name__ == "__main__":
    unittest.main()
