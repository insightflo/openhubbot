from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.test_broker_aliases import BROKER_PATH, REPO_ROOT, TOKEN, _create_legacy_db, _free_port


def _generate_ephemeral_service_account_json(project_id: str = "test-fcm-proj") -> str:
    """Generate an ephemeral RSA service-account JSON at test time (never committed)."""
    proc = subprocess.run(
        [
            "bun",
            "-e",
            f"""
import {{ generateKeyPairSync }} from "node:crypto";
const {{ privateKey }} = generateKeyPairSync("rsa", {{ modulusLength: 2048 }});
const pem = privateKey.export({{ type: "pkcs8", format: "pem" }});
console.log(JSON.stringify({{
  type: "service_account",
  project_id: {json.dumps(project_id)},
  client_email: "fcm-test@example.invalid",
  private_key: pem,
}}));
""",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"failed to generate ephemeral RSA key: {proc.stderr}")
    return proc.stdout.strip()


class FcmPushUnitTests(unittest.TestCase):
    """Pure unit tests for broker/fcm_push.ts via bun."""

    def _run_bun(self, script: str) -> dict:
        proc = subprocess.run(
            ["bun", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, f"bun failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        return json.loads(proc.stdout.strip())

    def test_disabled_env_and_invalid_credentials_never_crash_or_leak(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { createFcmPushModule } from "./broker/fcm_push.ts";

const warnings: string[] = [];
const db = new Database(":memory:");
const disabled = createFcmPushModule({ db, env: {}, warn: (m) => warnings.push(m) });
const capsDisabled = disabled.capabilities("default");
const sendDisabled = await disabled.sendToAll({ type: "test", title: "hi", body: "secret" });

const secretMarker = "SUPER_SECRET_PRIVATE_KEY_MATERIAL_DO_NOT_LOG";
const badJson = createFcmPushModule({
  db: new Database(":memory:"),
  env: { FCM_SERVICE_ACCOUNT_JSON: `{"private_key":"${secretMarker}",` },
  warn: (m) => warnings.push(m),
});
const missingPath = createFcmPushModule({
  db: new Database(":memory:"),
  env: { FCM_SERVICE_ACCOUNT_PATH: "/nonexistent/path/service-account.json" },
  warn: (m) => warnings.push(m),
});
const missingFields = createFcmPushModule({
  db: new Database(":memory:"),
  env: { FCM_SERVICE_ACCOUNT_JSON: JSON.stringify({ project_id: "p", private_key: secretMarker }) },
  warn: (m) => warnings.push(m),
});

const leaked = warnings.some((w) => w.includes(secretMarker));
console.log(JSON.stringify({
  disabledEnabled: disabled.isEnabled(),
  capsDisabled,
  sendDisabled,
  badJsonEnabled: badJson.isEnabled(),
  missingPathEnabled: missingPath.isEnabled(),
  missingFieldsEnabled: missingFields.isEnabled(),
  warningsCount: warnings.length,
  leaked,
}));
"""
        res = self._run_bun(script)
        self.assertFalse(res["disabledEnabled"])
        self.assertEqual(res["capsDisabled"], {"enabled": False, "active_devices": 0, "consecutive_failures": 0})
        self.assertNotIn("project_id", res["capsDisabled"])
        self.assertEqual(res["sendDisabled"], {"enabled": False, "sent": 0, "failed": 0, "revoked": 0})
        self.assertFalse(res["badJsonEnabled"])
        self.assertFalse(res["missingPathEnabled"])
        self.assertFalse(res["missingFieldsEnabled"])
        self.assertEqual(res["warningsCount"], 3)
        self.assertFalse(res["leaked"])

    def test_rs256_jwt_token_cache_and_stampede_dedup(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { createVerify, generateKeyPairSync } from "node:crypto";
import { createFcmPushModule } from "./broker/fcm_push.ts";

const { publicKey, privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-jwt-test",
  client_email: "sender@proj-jwt-test.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});

let now = 1_700_000_000_000;
let tokenCalls = 0;
let fcmCalls = 0;
const capturedAssertions: string[] = [];
const capturedFcmAuths: string[] = [];

const mockFetch = async (input: string | URL | Request, init?: RequestInit) => {
  const url = String(input);
  if (url === "https://oauth.test/token") {
    tokenCalls += 1;
    const body = new URLSearchParams(String(init?.body ?? ""));
    const assertion = body.get("assertion") ?? "";
    capturedAssertions.push(assertion);
    // Slight delay so concurrent sends test in-flight dedup.
    await new Promise((r) => setTimeout(r, 15));
    return new Response(JSON.stringify({ access_token: `tok-${tokenCalls}`, expires_in: 3600 }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }
  fcmCalls += 1;
  capturedFcmAuths.push(new Headers(init?.headers).get("Authorization") ?? "");
  return new Response(JSON.stringify({ name: "projects/proj-jwt-test/messages/1" }), { status: 200 });
};

const db = new Database(":memory:");
const fcm = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: mockFetch as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  fcmBaseUrl: "https://fcm.test",
  nowMs: () => now,
});

fcm.registerToken("default", { device_id: "d1", token: "fcm-tok-1" });
fcm.registerToken("default", { device_id: "d2", token: "fcm-tok-2" });

// Concurrent send shares a single OAuth token exchange.
await Promise.all([
  fcm.sendToAll({ type: "test" }),
  fcm.sendToAll({ type: "test" }),
]);
const callsAfterBurst = tokenCalls;

// Verify RS256 signature and claims on the JWT assertion.
const parts = capturedAssertions[0].split(".");
const header = JSON.parse(Buffer.from(parts[0], "base64url").toString("utf8"));
const claims = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
const verifier = createVerify("RSA-SHA256");
verifier.update(`${parts[0]}.${parts[1]}`);
const sigValid = verifier.verify(publicKey, Buffer.from(parts[2], "base64url"));

// Still cached at exp - 61s.
now += (3600 - 61) * 1000;
await fcm.sendToAll({ type: "test" });
const callsBeforeExpiry = tokenCalls;

// Refreshes at exp - 60s.
now += 1000;
await fcm.sendToAll({ type: "test" });
const callsAfterExpiry = tokenCalls;

const caps = fcm.capabilities("default");
const capsStr = JSON.stringify(caps);

console.log(JSON.stringify({
  header,
  claims,
  sigValid,
  callsAfterBurst,
  callsBeforeExpiry,
  callsAfterExpiry,
  fcmCalls,
  lastAuth: capturedFcmAuths[capturedFcmAuths.length - 1],
  caps,
  leaksEmail: capsStr.includes("iam.gserviceaccount.com"),
  leaksKey: capsStr.includes("PRIVATE KEY"),
  leaksToken: capsStr.includes("tok-"),
}));
"""
        res = self._run_bun(script)
        self.assertEqual(res["header"], {"alg": "RS256", "typ": "JWT"})
        self.assertEqual(res["claims"]["iss"], "sender@proj-jwt-test.iam.gserviceaccount.com")
        self.assertEqual(res["claims"]["aud"], "https://oauth.test/token")
        self.assertEqual(res["claims"]["scope"], "https://www.googleapis.com/auth/firebase.messaging")
        self.assertEqual(res["claims"]["exp"] - res["claims"]["iat"], 3600)
        self.assertTrue(res["sigValid"])
        self.assertEqual(res["callsAfterBurst"], 1)
        self.assertEqual(res["callsBeforeExpiry"], 1)
        self.assertEqual(res["callsAfterExpiry"], 2)
        self.assertEqual(res["lastAuth"], "Bearer tok-2")
        self.assertEqual(res["caps"], {"enabled": True, "project_id": "proj-jwt-test", "active_devices": 2, "consecutive_failures": 0})
        self.assertFalse(res["leaksEmail"])
        self.assertFalse(res["leaksKey"])
        self.assertFalse(res["leaksToken"])

    def test_privacy_mode_minimal_vs_preview_and_data_only_contract(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { generateKeyPairSync } from "node:crypto";
import { createFcmPushModule } from "./broker/fcm_push.ts";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-privacy",
  client_email: "sender@proj-privacy.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});

const sentMessages: Array<Record<string, unknown>> = [];
const mockFetch = async (input: string | URL | Request, init?: RequestInit) => {
  if (String(input).includes("oauth")) {
    return new Response(JSON.stringify({ access_token: "acc-1", expires_in: 3600 }), { status: 200 });
  }
  sentMessages.push(JSON.parse(String(init?.body ?? "{}")));
  return new Response(JSON.stringify({ name: "msg/1" }), { status: 200 });
};

const db = new Database(":memory:");
const fcm = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: mockFetch as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  fcmBaseUrl: "https://fcm.test",
  nowMs: () => 1_700_000_000_000,
});

// Default privacy_mode must be minimal.
const regMin = fcm.registerToken("default", { device_id: "dev-min", token: "tok-min" });
const regPrev = fcm.registerToken("default", { device_id: "dev-prev", token: "tok-prev", privacy_mode: "preview" });

const secretBody = "CONFIDENTIAL_BODY_" + "가".repeat(200);
const longTitle = "🔔".repeat(100);
await fcm.sendToAll({
  type: "approval",
  title: longTitle,
  body: secretBody,
  url: "/dashboard#object=approval:7",
  room_id: "approval:7",
  message_id: 42,
  approval_id: 7,
  task_id: 9,
  schedule_id: 11,
  tag: "approval-7-r2",
});

const byTok = new Map<string, any>();
for (const m of sentMessages as any[]) {
  byTok.set(m.message.token, m.message);
}
const minMsg = byTok.get("tok-min");
const prevMsg = byTok.get("tok-prev");
const allMinStringValues = Object.values(minMsg.data).every((v) => typeof v === "string");
const allPrevStringValues = Object.values(prevMsg.data).every((v) => typeof v === "string");

console.log(JSON.stringify({
  regMinMode: regMin.privacy_mode,
  regPrevMode: regPrev.privacy_mode,
  minHasNotification: "notification" in minMsg,
  prevHasNotification: "notification" in prevMsg,
  minPriority: minMsg.android?.priority,
  minData: minMsg.data,
  prevData: prevMsg.data,
  prevTitleLen: Array.from(prevMsg.data.title ?? "").length,
  prevBodyLen: Array.from(prevMsg.data.body ?? "").length,
  allMinStringValues,
  allPrevStringValues,
}));
"""
        res = self._run_bun(script)
        self.assertEqual(res["regMinMode"], "minimal")
        self.assertEqual(res["regPrevMode"], "preview")
        self.assertFalse(res["minHasNotification"])
        self.assertFalse(res["prevHasNotification"])
        self.assertEqual(res["minPriority"], "HIGH")
        self.assertTrue(res["allMinStringValues"])
        self.assertTrue(res["allPrevStringValues"])
        min_data = res["minData"]
        self.assertNotIn("title", min_data)
        self.assertNotIn("body", min_data)
        self.assertEqual(min_data["type"], "approval")
        self.assertEqual(min_data["hub_id"], "default")
        self.assertEqual(min_data["room_id"], "approval:7")
        self.assertEqual(min_data["message_id"], "42")
        self.assertEqual(min_data["approval_id"], "7")
        self.assertEqual(min_data["task_id"], "9")
        self.assertEqual(min_data["schedule_id"], "11")
        self.assertEqual(min_data["route"], "#object=approval:7")
        self.assertEqual(min_data["tag"], "approval-7-r2")
        self.assertIn("sent_at", min_data)
        self.assertEqual(res["prevTitleLen"], 80)
        self.assertEqual(res["prevBodyLen"], 140)
        self.assertIn("CONFIDENTIAL_BODY_", res["prevData"]["body"])

    def test_rotation_multitenant_isolation_and_unregistered_revocation(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { generateKeyPairSync } from "node:crypto";
import { createFcmPushModule, shouldRevokeTokenFromFcmError } from "./broker/fcm_push.ts";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-revoke",
  client_email: "sender@proj-revoke.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});

const statusByToken: Record<string, { status: number; body: string }> = {
  "tok-ok": { status: 200, body: JSON.stringify({ name: "ok" }) },
  "tok-404": { status: 404, body: JSON.stringify({ error: { status: "NOT_FOUND", message: "gone" } }) },
  "tok-unreg": {
    status: 404,
    body: JSON.stringify({
      error: {
        status: "UNREGISTERED",
        details: [{ "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError", errorCode: "UNREGISTERED" }],
      },
    }),
  },
  "tok-invalid-arg-token": {
    status: 400,
    body: JSON.stringify({
      error: {
        status: "INVALID_ARGUMENT",
        message: "The registration token is not a valid FCM registration token",
      },
    }),
  },
  "tok-invalid-arg-payload": {
    status: 400,
    body: JSON.stringify({
      error: {
        status: "INVALID_ARGUMENT",
        message: "Unknown field foo in payload",
      },
    }),
  },
  "tok-hub-b": { status: 200, body: JSON.stringify({ name: "ok-b" }) },
};

const deliveredTokens: string[] = [];
const mockFetch = async (input: string | URL | Request, init?: RequestInit) => {
  if (String(input).includes("oauth")) {
    return new Response(JSON.stringify({ access_token: "acc-r", expires_in: 3600 }), { status: 200 });
  }
  const msg = JSON.parse(String(init?.body ?? "{}"));
  const tok = msg.message.token as string;
  deliveredTokens.push(tok);
  const plan = statusByToken[tok] ?? { status: 500, body: "boom" };
  return new Response(plan.body, { status: plan.status });
};

const db = new Database(":memory:");
const fcm = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: mockFetch as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  fcmBaseUrl: "https://fcm.test",
});

// Token rotation on same (hub_id, device_id) revokes stale row atomically.
const r1 = fcm.registerToken("hub-a", { device_id: "phone-1", token: "tok-stale" });
const r2 = fcm.registerToken("hub-a", { device_id: "phone-1", token: "tok-ok" });
// Re-registering previously revoked token revokes current active row cleanly.
const r3 = fcm.registerToken("hub-a", { device_id: "phone-1", token: "tok-stale" });
const r4 = fcm.registerToken("hub-a", { device_id: "phone-1", token: "tok-ok" });

// Register remaining test tokens in hub-a and same device_id in hub-b.
fcm.registerToken("hub-a", { device_id: "phone-2", token: "tok-404" });
fcm.registerToken("hub-a", { device_id: "phone-3", token: "tok-unreg" });
fcm.registerToken("hub-a", { device_id: "phone-4", token: "tok-invalid-arg-token" });
fcm.registerToken("hub-a", { device_id: "phone-5", token: "tok-invalid-arg-payload" });
fcm.registerToken("hub-b", { device_id: "phone-1", token: "tok-hub-b" });

// Cross-tenant revoke must not affect hub-b.
const crossRevoke = fcm.revokeToken("hub-a", { token: "tok-hub-b" });

const sendRes = await fcm.sendToAll({ type: "message", room_id: "all" }, { hubId: "hub-a" });
const activeRowsA = db.query("SELECT device_id, token, last_sent_at FROM fcm_device_tokens WHERE hub_id = 'hub-a' AND revoked_at IS NULL ORDER BY device_id").all();
const revokedRowsA = db.query("SELECT device_id, token FROM fcm_device_tokens WHERE hub_id = 'hub-a' AND revoked_at IS NOT NULL ORDER BY id").all();
const activeB = fcm.countActiveDevices("hub-b");

// Unrelated 400 and bare/HTML 404 must not trigger revoke; structured FCM errors must.
const revokeHelper = {
  r404Empty: shouldRevokeTokenFromFcmError(404, ""),
  r404Html: shouldRevokeTokenFromFcmError(404, "<html>404 Not Found</html>"),
  r404NotFoundJson: shouldRevokeTokenFromFcmError(404, statusByToken["tok-404"].body),
  unreg: shouldRevokeTokenFromFcmError(400, JSON.stringify({ error: { status: "UNREGISTERED" } })),
  tokArg: shouldRevokeTokenFromFcmError(400, statusByToken["tok-invalid-arg-token"].body),
  payloadArg: shouldRevokeTokenFromFcmError(400, statusByToken["tok-invalid-arg-payload"].body),
  badJson: shouldRevokeTokenFromFcmError(400, "not-json"),
};

// Re-sending after auto-revoke skips revoked tokens and leaves only tok-ok + tok-invalid-arg-payload.
const resultStr = JSON.stringify(sendRes);
console.log(JSON.stringify({
  r1Active: r1.active_devices,
  r2Active: r2.active_devices,
  r3Active: r3.active_devices,
  r4Active: r4.active_devices,
  crossRevoke,
  sendRes,
  activeCountA: activeRowsA.length,
  activeDevicesA: (activeRowsA as any[]).map((r) => r.device_id),
  okHasLastSent: Boolean((activeRowsA as any[]).find((r) => r.device_id === "phone-1")?.last_sent_at),
  revokedTokensA: (revokedRowsA as any[]).map((r) => r.token),
  deliveredHubB: deliveredTokens.includes("tok-hub-b"),
  activeB,
  revokeHelper,
  leaksTokenInResult: resultStr.includes("tok-"),
}));
"""
        res = self._run_bun(script)
        self.assertEqual(res["r1Active"], 1)
        self.assertEqual(res["r2Active"], 1)
        self.assertEqual(res["r3Active"], 1)
        self.assertEqual(res["r4Active"], 1)
        self.assertEqual(res["crossRevoke"], {"ok": True, "revoked": 0})
        self.assertEqual(res["sendRes"], {"enabled": True, "sent": 1, "failed": 1, "revoked": 3})
        self.assertEqual(res["activeDevicesA"], ["phone-1", "phone-5"])
        self.assertTrue(res["okHasLastSent"])
        self.assertIn("tok-stale", res["revokedTokensA"])
        self.assertIn("tok-404", res["revokedTokensA"])
        self.assertIn("tok-unreg", res["revokedTokensA"])
        self.assertIn("tok-invalid-arg-token", res["revokedTokensA"])
        self.assertFalse(res["deliveredHubB"])
        self.assertEqual(res["activeB"], 1)
        self.assertEqual(res["revokeHelper"], {
            "r404Empty": False,
            "r404Html": False,
            "r404NotFoundJson": True,
            "unreg": True,
            "tokArg": True,
            "payloadArg": False,
            "badJson": False,
        })
        self.assertFalse(res["leaksTokenInResult"])

    def test_cross_tenant_active_token_hijack_rejected_and_reassignment_clears_last_sent(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { generateKeyPairSync } from "node:crypto";
import { FcmTokenConflictError, createFcmPushModule } from "./broker/fcm_push.ts";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-tenant",
  client_email: "sender@proj-tenant.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});
const mockFetch = async (input: string | URL | Request) => {
  if (String(input).includes("oauth")) {
    return new Response(JSON.stringify({ access_token: "acc-t", expires_in: 3600 }), { status: 200 });
  }
  return new Response(JSON.stringify({ name: "msg/ok" }), { status: 200 });
};

const db = new Database(":memory:");
const fcm = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: mockFetch as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  fcmBaseUrl: "https://fcm.test",
});

fcm.registerToken("hub-a", { device_id: "phone-a", token: "tok-shared" });
await fcm.sendToAll({ type: "test" }, { hubId: "hub-a" });
const beforeLastSent = (db.query("SELECT last_sent_at FROM fcm_device_tokens WHERE token = 'tok-shared'").get() as any).last_sent_at;

// Hub B owns its own device token before attempting hijack.
fcm.registerToken("hub-b", { device_id: "phone-b", token: "tok-b-orig" });
let hijackError = "";
try {
  fcm.registerToken("hub-b", { device_id: "phone-b", token: "tok-shared" });
} catch (err) {
  hijackError = err instanceof FcmTokenConflictError ? "conflict" : String(err);
}

const afterAttemptShared = db.query("SELECT hub_id, device_id, revoked_at FROM fcm_device_tokens WHERE token = 'tok-shared'").get() as any;
const afterAttemptHubBOrig = db.query("SELECT hub_id, device_id, revoked_at FROM fcm_device_tokens WHERE token = 'tok-b-orig'").get() as any;

// Once Hub A revokes tok-shared, Hub B may claim it and last_sent_at must reset to NULL.
fcm.revokeToken("hub-a", { token: "tok-shared" });
fcm.registerToken("hub-b", { device_id: "phone-b", token: "tok-shared" });
const reassigned = db.query("SELECT hub_id, device_id, revoked_at, last_sent_at FROM fcm_device_tokens WHERE token = 'tok-shared'").get() as any;

console.log(JSON.stringify({
  hadLastSent: Boolean(beforeLastSent),
  hijackError,
  afterAttemptShared,
  afterAttemptHubBOrig,
  reassigned,
}));
"""
        res = self._run_bun(script)
        self.assertTrue(res["hadLastSent"])
        self.assertEqual(res["hijackError"], "conflict")
        self.assertEqual(res["afterAttemptShared"], {"hub_id": "hub-a", "device_id": "phone-a", "revoked_at": None})
        self.assertEqual(res["afterAttemptHubBOrig"], {"hub_id": "hub-b", "device_id": "phone-b", "revoked_at": None})
        self.assertEqual(res["reassigned"], {
            "hub_id": "hub-b",
            "device_id": "phone-b",
            "revoked_at": None,
            "last_sent_at": None,
        })

    def test_late_401_does_not_evict_concurrently_refreshed_access_token(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { generateKeyPairSync } from "node:crypto";
import { createFcmPushModule } from "./broker/fcm_push.ts";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-401",
  client_email: "sender@proj-401.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});

let now = 1_700_000_000_000;
let tokenCalls = 0;
let releaseLate401!: () => void;
const late401Gate = new Promise<void>((resolve) => { releaseLate401 = resolve; });
let fcmCall = 0;

const mockFetch = async (input: string | URL | Request, init?: RequestInit) => {
  if (String(input).includes("oauth")) {
    tokenCalls += 1;
    return new Response(JSON.stringify({ access_token: `tok-${tokenCalls}`, expires_in: 120 }), { status: 200 });
  }
  fcmCall += 1;
  const auth = new Headers(init?.headers).get("Authorization") ?? "";
  if (fcmCall === 1) {
    // Hold first request (using tok-1) until after tok-2 is minted and cached.
    await late401Gate;
    return new Response(JSON.stringify({ error: { status: "UNAUTHENTICATED" } }), { status: 401 });
  }
  return new Response(JSON.stringify({ name: `ok-${auth}` }), { status: 200 });
};

const db = new Database(":memory:");
const fcm = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: mockFetch as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  fcmBaseUrl: "https://fcm.test",
  nowMs: () => now,
});
fcm.registerToken("default", { device_id: "d1", token: "fcm-1" });

// Kick off send #1 with tok-1 (in-flight).
const firstSend = fcm.sendToAll({ type: "test" });
await new Promise((r) => setTimeout(r, 15));

// Advance past tok-1 cache window (120 - 60 = 60s) and run send #2 to mint tok-2.
now += 61_000;
await fcm.sendToAll({ type: "test" });
const tokensAfterSecond = tokenCalls;

// Now let the late 401 for tok-1 complete.
releaseLate401();
await firstSend;

// Send #3 must reuse tok-2 (no extra OAuth token exchange).
await fcm.sendToAll({ type: "test" });
console.log(JSON.stringify({ tokensAfterSecond, tokensAfterThird: tokenCalls }));
"""
        res = self._run_bun(script)
        self.assertEqual(res["tokensAfterSecond"], 2)
        self.assertEqual(res["tokensAfterThird"], 2)

    def test_disabled_send_still_validates_device_id(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { createFcmPushModule } from "./broker/fcm_push.ts";
import { RequestValidationError } from "./broker/link_preview.ts";

const db = new Database(":memory:");
const disabled = createFcmPushModule({ db, env: {} });
let errKind = "";
try {
  await disabled.sendToAll({ type: "test" }, { deviceId: "bad device id!" });
} catch (err) {
  errKind = err instanceof RequestValidationError ? "validation" : String(err);
}
console.log(JSON.stringify({ errKind }));
"""
        res = self._run_bun(script)
        self.assertEqual(res["errKind"], "validation")

    def test_send_error_isolation_on_oauth_and_network_failure(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { generateKeyPairSync } from "node:crypto";
import { createFcmPushModule } from "./broker/fcm_push.ts";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-fail",
  client_email: "sender@proj-fail.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});

const warnings: string[] = [];
const db = new Database(":memory:");
const fcmOauthFail = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: (async () => new Response("secret error detail", { status: 500 })) as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  warn: (m) => warnings.push(m),
  sleep: async () => {},
});
fcmOauthFail.registerToken("default", { device_id: "p1", token: "t1" });
const oauthFailRes = await fcmOauthFail.sendToAll({ type: "test" });

let call = 0;
const fcmNetFail = createFcmPushModule({
  db,
  env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
  fetchImpl: (async () => {
    call += 1;
    if (call === 1) {
      return new Response(JSON.stringify({ access_token: "acc-ok", expires_in: 3600 }), { status: 200 });
    }
    throw new Error("socket hang up");
  }) as typeof fetch,
  tokenUrl: "https://oauth.test/token",
  fcmBaseUrl: "https://fcm.test",
  warn: (m) => warnings.push(m),
  sleep: async () => {},
});
const netFailRes = await fcmNetFail.sendToAll({ type: "test" });
console.log(JSON.stringify({ oauthFailRes, netFailRes, warnings }));
"""
        res = self._run_bun(script)
        self.assertEqual(res["oauthFailRes"], {"enabled": True, "sent": 0, "failed": 1, "revoked": 0})
        self.assertEqual(res["netFailRes"], {"enabled": True, "sent": 0, "failed": 1, "revoked": 0})
        self.assertFalse(any("secret error detail" in w for w in res["warnings"]))

    def test_transient_retries_401_refresh_and_consecutive_failures(self) -> None:
        script = r"""
import { Database } from "bun:sqlite";
import { generateKeyPairSync } from "node:crypto";
import { createFcmPushModule } from "./broker/fcm_push.ts";

const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const saJson = JSON.stringify({
  project_id: "proj-retry",
  client_email: "sender@proj-retry.iam.gserviceaccount.com",
  private_key: privateKey.export({ type: "pkcs8", format: "pem" }),
});

function makeModule(
  handler: (url: string, init?: RequestInit) => Promise<Response>,
  delays: number[],
  warnings: string[],
  customDelays?: number[],
) {
  const db = new Database(":memory:");
  const mod = createFcmPushModule({
    db,
    env: { FCM_SERVICE_ACCOUNT_JSON: saJson },
    fetchImpl: (async (input: string | URL | Request, init?: RequestInit) => handler(String(input), init)) as typeof fetch,
    tokenUrl: "https://oauth.test/token",
    fcmBaseUrl: "https://fcm.test",
    warn: (m) => warnings.push(m),
    sleep: async (ms) => { delays.push(ms); },
    ...(customDelays ? { retryDelaysMs: customDelays } : {}),
  });
  mod.registerToken("default", { device_id: "d1", token: "SECRET_FCM_TOKEN_VALUE" });
  return mod;
}

// 1) 503 then 200 -> 1 success, consecutive_failures == 0
const d1: number[] = [];
const w1: string[] = [];
let c1 = 0;
const m1 = makeModule(async (url) => {
  if (url.includes("oauth")) return new Response(JSON.stringify({ access_token: "t1", expires_in: 3600 }), { status: 200 });
  c1 += 1;
  if (c1 === 1) return new Response(JSON.stringify({ error: { status: "UNAVAILABLE" } }), { status: 503 });
  return new Response(JSON.stringify({ name: "ok" }), { status: 200 });
}, d1, w1);
const r1 = await m1.sendToAll({ type: "message", body: "SENSITIVE_BODY_TEXT" });
const caps1 = m1.capabilities("default");

// 2) Persistent 503 -> 3 retries (4 total attempts), default [1000, 5000, 30000] backoff, content-free warning, consecutive_failures incremented
const d2: number[] = [];
const w2: string[] = [];
let c2 = 0;
const m2 = makeModule(async (url) => {
  if (url.includes("oauth")) return new Response(JSON.stringify({ access_token: "t2", expires_in: 3600 }), { status: 200 });
  c2 += 1;
  return new Response(JSON.stringify({
    error: {
      status: "UNAVAILABLE",
      message: "INTERNAL_SECRET_MSG",
      details: [{ errorCode: "UNAVAILABLE" }],
    },
  }), { status: 503 });
}, d2, w2);
const r2 = await m2.sendToAll({ type: "message", body: "SENSITIVE_BODY_TEXT" });
const caps2 = m2.capabilities("default");
const warnLeak = w2.some((w) => w.includes("SECRET_FCM_TOKEN_VALUE") || w.includes("SENSITIVE_BODY_TEXT") || w.includes("INTERNAL_SECRET_MSG"));

// 3) 429 retries and succeeds on retry
const d3: number[] = [];
const w3: string[] = [];
let c3 = 0;
const m3 = makeModule(async (url) => {
  if (url.includes("oauth")) return new Response(JSON.stringify({ access_token: "t3", expires_in: 3600 }), { status: 200 });
  c3 += 1;
  if (c3 === 1) return new Response(JSON.stringify({ error: { status: "RESOURCE_EXHAUSTED" } }), { status: 429 });
  return new Response(JSON.stringify({ name: "ok" }), { status: 200 });
}, d3, w3);
const r3 = await m3.sendToAll({ type: "test" });

// 4) 401 refreshes OAuth token once and succeeds
const d4: number[] = [];
const w4: string[] = [];
let oauth4 = 0;
let fcm4 = 0;
const authSeen4: string[] = [];
const m4 = makeModule(async (url, init) => {
  if (url.includes("oauth")) {
    oauth4 += 1;
    return new Response(JSON.stringify({ access_token: `acc-${oauth4}`, expires_in: 3600 }), { status: 200 });
  }
  fcm4 += 1;
  authSeen4.push(new Headers(init?.headers).get("Authorization") ?? "");
  if (fcm4 === 1) return new Response(JSON.stringify({ error: { status: "UNAUTHENTICATED" } }), { status: 401 });
  return new Response(JSON.stringify({ name: "ok" }), { status: 200 });
}, d4, w4);
const r4 = await m4.sendToAll({ type: "test" });
const caps4 = m4.capabilities("default");

// 5) Permanent 404/UNREGISTERED does NOT retry
const d5: number[] = [];
const w5: string[] = [];
let c5 = 0;
const m5 = makeModule(async (url) => {
  if (url.includes("oauth")) return new Response(JSON.stringify({ access_token: "t5", expires_in: 3600 }), { status: 200 });
  c5 += 1;
  return new Response(JSON.stringify({ error: { status: "UNREGISTERED" } }), { status: 404 });
}, d5, w5);
const r5 = await m5.sendToAll({ type: "test" });

console.log(JSON.stringify({
  case1: { r: r1, attempts: c1, delays: d1, cf: caps1.consecutive_failures },
  case2: { r: r2, attempts: c2, delays: d2, warnings: w2, warnLeak, cf: caps2.consecutive_failures },
  case3: { r: r3, attempts: c3, delays: d3 },
  case4: { r: r4, oauthCalls: oauth4, fcmCalls: fcm4, authSeen: authSeen4, delays: d4, cf: caps4.consecutive_failures },
  case5: { r: r5, attempts: c5, delays: d5 },
}));
"""
        res = self._run_bun(script)
        self.assertEqual(res["case1"], {"r": {"enabled": True, "sent": 1, "failed": 0, "revoked": 0}, "attempts": 2, "delays": [1000], "cf": 0})
        self.assertEqual(res["case2"]["r"], {"enabled": True, "sent": 0, "failed": 1, "revoked": 0})
        self.assertEqual(res["case2"]["attempts"], 4)
        self.assertEqual(res["case2"]["delays"], [1000, 5000, 30000])
        self.assertEqual(res["case2"]["cf"], 1)
        self.assertFalse(res["case2"]["warnLeak"])
        self.assertTrue(any("503" in w and "UNAVAILABLE" in w for w in res["case2"]["warnings"]))
        self.assertEqual(res["case3"], {"r": {"enabled": True, "sent": 1, "failed": 0, "revoked": 0}, "attempts": 2, "delays": [1000]})
        self.assertEqual(res["case4"], {
            "r": {"enabled": True, "sent": 1, "failed": 0, "revoked": 0},
            "oauthCalls": 2,
            "fcmCalls": 2,
            "authSeen": ["Bearer acc-1", "Bearer acc-2"],
            "delays": [],
            "cf": 0,
        })
        self.assertEqual(res["case5"], {"r": {"enabled": True, "sent": 0, "failed": 0, "revoked": 1}, "attempts": 1, "delays": []})


class FcmPushBrokerE2ETests(unittest.TestCase):
    """End-to-end HTTP, auth boundary, schema, and escalation tests against broker.remote-hub.ts."""

    def _start_broker(
        self,
        extra_env: dict[str, str] | None = None,
        *,
        preload_path: Path | None = None,
    ) -> tuple[subprocess.Popen[str], str, Path, tempfile.TemporaryDirectory[str]]:
        tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(tmpdir.name) / "hub.db"
        _create_legacy_db(db_path)
        port = _free_port()
        env = {
            **os.environ,
            "CLAUDE_PEERS_PORT": str(port),
            "CLAUDE_PEERS_DB": str(db_path),
            "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            "CLAUDE_PEERS_STALE_TIMEOUT_MS": "60000",
            "FCM_SERVICE_ACCOUNT_PATH": "",
            "FCM_SERVICE_ACCOUNT_JSON": "",
        }
        if extra_env:
            env.update(extra_env)
        cmd = ["bun"]
        if preload_path is not None:
            cmd.extend(["--preload", str(preload_path)])
        cmd.append(str(BROKER_PATH))
        proc = subprocess.Popen(
            cmd,
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 10.0
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{base_url}/health", timeout=1) as resp:
                    if resp.status == 200:
                        return proc, base_url, db_path, tmpdir
            except Exception:
                time.sleep(0.05)
        proc.kill()
        proc.wait(timeout=5)
        tmpdir.cleanup()
        raise RuntimeError("broker did not become healthy in time")

    def _stop_broker(self, proc: subprocess.Popen[str], tmpdir: tempfile.TemporaryDirectory[str]) -> None:
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
            proc.wait(timeout=5)
        tmpdir.cleanup()

    def _req(
        self,
        base_url: str,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        token: str = TOKEN,
        raw_body: bytes | None = None,
        content_type: str | None = "application/json",
    ) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {token}"}
        data = None
        if raw_body is not None:
            data = raw_body
            if content_type:
                headers["Content-Type"] = content_type
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            text = err.read().decode("utf-8")
            try:
                payload = json.loads(text)
            except Exception:
                payload = {"raw": text}
            return err.code, payload

    def test_routes_validation_peer_token_boundary_and_disabled_fallback(self) -> None:
        proc, base_url, db_path, tmpdir = self._start_broker()
        try:
            # Disabled capabilities
            status, caps = self._req(base_url, "GET", "/api/push/capabilities")
            self.assertEqual(status, 200)
            self.assertEqual(caps["web_push"], {"enabled": True, "count": 0})
            self.assertEqual(caps["fcm"], {"enabled": False, "active_devices": 0, "consecutive_failures": 0})
            self.assertNotIn("project_id", caps["fcm"])

            # Validation failures
            for bad in (
                {"device_id": "bad id", "token": "t1"},
                {"device_id": "dev-1", "token": ""},
                {"device_id": "dev-1", "token": "t1", "platform": "windows"},
                {"device_id": "dev-1", "token": "t1", "privacy_mode": "full"},
            ):
                st, _ = self._req(base_url, "POST", "/api/push/fcm/register", bad)
                self.assertEqual(st, 400, f"expected 400 for {bad}")

            # Register + rotate on same device_id
            st, r1 = self._req(base_url, "POST", "/api/push/fcm/register", {
                "device_id": "android-1",
                "token": "fcm-token-v1",
                "platform": "android",
                "app_version": "0.8.78",
                "label": "Pixel",
            })
            self.assertEqual(st, 201)
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["active_devices"], 1)
            self.assertEqual(r1["privacy_mode"], "minimal")

            st, r2 = self._req(base_url, "POST", "/api/push/fcm/register", {
                "device_id": "android-1",
                "token": "fcm-token-v2",
                "privacy_mode": "preview",
            })
            self.assertEqual(st, 201)
            self.assertEqual(r2["active_devices"], 1)
            self.assertEqual(r2["privacy_mode"], "preview")
            self.assertNotEqual(r1["id"], r2["id"])

            # push_subscriptions untouched
            conn = sqlite3.connect(db_path)
            try:
                web_count = conn.execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0]
                revoked_v1 = conn.execute(
                    "SELECT revoked_at FROM fcm_device_tokens WHERE token = 'fcm-token-v1'"
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(web_count, 0)
            self.assertIsNotNone(revoked_v1)

            # Test push while disabled works (empty body and JSON body) without leaking tokens.
            st, test_empty = self._req(base_url, "POST", "/api/push/fcm/test", content_type=None)
            self.assertEqual(st, 200)
            self.assertEqual(test_empty, {"ok": True, "enabled": False, "sent": 0, "failed": 0, "revoked": 0})
            st, test_bad = self._req(base_url, "POST", "/api/push/fcm/test", raw_body=b"{not-json")
            self.assertEqual(st, 400)
            st, test_bad_dev = self._req(base_url, "POST", "/api/push/fcm/test", {"device_id": "bad id!"})
            self.assertEqual(st, 400)
            st, test_ok = self._req(base_url, "POST", "/api/push/fcm/test", {"device_id": "android-1"})
            self.assertEqual(st, 200)
            self.assertNotIn("fcm-token-v2", json.dumps(test_ok))

            # Peer-token callers must be denied on all /api/push/* routes.
            st, created_bot = self._req(base_url, "POST", "/api/peers", {"id": "bot-push-guard", "role": "worker", "alias": "Bot"})
            self.assertIn(st, (200, 201), f"create peer failed: {created_bot}")
            bot_id = created_bot["peer"]["id"] if "peer" in created_bot else created_bot["id"]
            st, tok_resp = self._req(base_url, "POST", f"/api/peers/{bot_id}/tokens", {"label": "guard-test"})
            self.assertIn(st, (200, 201), f"issue token failed: {tok_resp}")
            peer_tok = tok_resp["token"]
            for m, p, b in (
                ("GET", "/api/push/capabilities", None),
                ("POST", "/api/push/fcm/register", {"device_id": "d", "token": "t"}),
                ("DELETE", "/api/push/fcm/register?device_id=android-1", None),
                ("POST", "/api/push/fcm/test", {}),
            ):
                pst, _ = self._req(base_url, m, p, b, token=peer_tok)
                self.assertEqual(pst, 403, f"peer token must be forbidden on {m} {p}")

            # Soft-revoke via query param and JSON body.
            st, del_empty = self._req(base_url, "DELETE", "/api/push/fcm/register")
            self.assertEqual(st, 400)
            st, del_q = self._req(base_url, "DELETE", "/api/push/fcm/register?device_id=android-1")
            self.assertEqual(st, 200)
            self.assertEqual(del_q, {"ok": True, "revoked": 1})

            st, _ = self._req(base_url, "POST", "/api/push/fcm/register", {"device_id": "android-2", "token": "fcm-tok-b"})
            self.assertEqual(st, 201)
            st, del_body = self._req(base_url, "DELETE", "/api/push/fcm/register", {"token": "fcm-tok-b"})
            self.assertEqual(st, 200)
            self.assertEqual(del_body, {"ok": True, "revoked": 1})

            # Capabilities shows 0 active devices after revocations.
            st, caps_after = self._req(base_url, "GET", "/api/push/capabilities")
            self.assertEqual(st, 200)
            self.assertEqual(caps_after["fcm"]["active_devices"], 0)
        finally:
            self._stop_broker(proc, tmpdir)

    def test_fcm_only_device_fires_escalations_and_preserves_alert_log(self) -> None:
        sa_json = _generate_ephemeral_service_account_json("test-fcm-e2e")
        proc, base_url, db_path, tmpdir = self._start_broker({"FCM_SERVICE_ACCOUNT_JSON": sa_json})
        try:
            st, caps = self._req(base_url, "GET", "/api/push/capabilities")
            self.assertEqual(st, 200)
            self.assertEqual(caps["fcm"], {"enabled": True, "project_id": "test-fcm-e2e", "active_devices": 0, "consecutive_failures": 0})
            self.assertNotIn("PRIVATE KEY", json.dumps(caps))
            self.assertNotIn("example.invalid", json.dumps(caps))

            st, reg = self._req(base_url, "POST", "/api/push/fcm/register", {
                "device_id": "fcm-only-1",
                "token": "fcm-only-token",
            })
            self.assertEqual(st, 201)
            self.assertEqual(reg["active_devices"], 1)

            # Create human + bots (no push_subscriptions rows at all).
            st, human = self._req(base_url, "POST", "/api/peers", {"id": "ceo", "role": "human", "alias": "CEO"})
            self.assertEqual(st, 201)
            st, bot = self._req(base_url, "POST", "/api/peers", {"id": "worker1", "role": "worker", "alias": "Worker1"})
            self.assertEqual(st, 201)
            st, _ = self._req(base_url, "PATCH", f"/api/peers/{bot['id']}", {"notify_mode": "all"})
            self.assertEqual(st, 200)
            st, off_bot = self._req(base_url, "POST", "/api/peers", {"id": "offbot", "role": "worker", "alias": "OffBot"})
            self.assertEqual(st, 201)
            st, _ = self._req(base_url, "PATCH", f"/api/peers/{off_bot['id']}", {"notify_mode": "off"})
            self.assertEqual(st, 200)

            # Approval escalation claims fcm_push (and NOT web_push since web count is 0).
            st, appr = self._req(base_url, "POST", "/api/approvals", {
                "requester_id": bot["id"],
                "target_human_id": human["id"],
                "title": "FCM 승인 테스트",
                "summary": "only fcm device",
            })
            self.assertEqual(st, 201)
            appr_key = f"approval:{appr['approval']['id']}"

            # Task review escalation claims fcm_push when transitioned by a bot actor.
            st, task_resp = self._req(base_url, "POST", "/api/tasks", {
                "title": "FCM 검토 테스트",
                "assignees": [bot["id"]],
            })
            self.assertEqual(st, 201)
            task_id = task_resp["task"]["id"] if "task" in task_resp else task_resp["id"]
            st, _ = self._req(base_url, "PATCH", f"/api/tasks/{task_id}", {
                "status": "review",
                "by": bot["id"],
            })
            self.assertEqual(st, 200)
            task_key = f"task:{task_id}"

            # #379: When HubBot is NOT `off`, a muted (`off`) bot's approval card
            # still claims fcm_push under HubBot.
            st, off_appr_fronted = self._req(base_url, "POST", "/api/approvals", {
                "requester_id": off_bot["id"],
                "target_human_id": human["id"],
                "title": "허브봇 대리 승인",
                "summary": "fronted by hubbot",
            })
            self.assertEqual(st, 201)
            off_fronted_key = f"approval:{off_appr_fronted['approval']['id']}"

            # Message alert still records hub_alert_dispatch_log / hub.alert_message_ids (#363 contract).
            st, msg = self._req(base_url, "POST", "/send-message", {
                "from_id": bot["id"],
                "to_id": human["id"],
                "text": "FCM 알림 로그 보존 확인",
            })
            self.assertIn(st, (200, 201))

            # Turning HubBot `off` suppresses the muted bot's approval claims too.
            st, _ = self._req(base_url, "PATCH", "/api/peers/hubbot", {"notify_mode": "off"})
            self.assertEqual(st, 200)
            st, off_appr_silent = self._req(base_url, "POST", "/api/approvals", {
                "requester_id": off_bot["id"],
                "target_human_id": human["id"],
                "title": "차단 승인",
                "summary": "muted",
            })
            self.assertEqual(st, 201)
            off_silent_key = f"approval:{off_appr_silent['approval']['id']}"

            conn = sqlite3.connect(db_path)
            try:
                msg_row = conn.execute(
                    "SELECT id FROM messages WHERE from_id = ? AND text = ? ORDER BY id DESC LIMIT 1",
                    (bot["id"], "FCM 알림 로그 보존 확인"),
                ).fetchone()
                self.assertIsNotNone(msg_row)
                msg_id = msg_row[0]
                appr_channels = [
                    r[0] for r in conn.execute(
                        "SELECT channel FROM escalation_dispatches WHERE object_key = ?", (appr_key,)
                    ).fetchall()
                ]
                task_channels = [
                    r[0] for r in conn.execute(
                        "SELECT channel FROM escalation_dispatches WHERE object_key = ?", (task_key,)
                    ).fetchall()
                ]
                off_fronted_channels = [
                    r[0] for r in conn.execute(
                        "SELECT channel FROM escalation_dispatches WHERE object_key = ?", (off_fronted_key,)
                    ).fetchall()
                ]
                off_silent_claims = conn.execute(
                    "SELECT COUNT(*) FROM escalation_dispatches WHERE object_key = ?", (off_silent_key,)
                ).fetchone()[0]
                alert_log = conn.execute(
                    "SELECT kind FROM hub_alert_dispatch_log WHERE message_id = ?", (msg_id,)
                ).fetchone()
            finally:
                conn.close()

            self.assertEqual(appr_channels, ["fcm_push"])
            self.assertEqual(task_channels, ["fcm_push"])
            self.assertEqual(off_fronted_channels, ["fcm_push"])
            self.assertEqual(off_silent_claims, 0)
            self.assertIsNotNone(alert_log)
            st, snap = self._req(base_url, "GET", "/api/snapshot")
            self.assertEqual(st, 200)
            self.assertIn(msg_id, snap.get("hub", {}).get("alert_message_ids", []))
        finally:
            self._stop_broker(proc, tmpdir)

    def test_muted_bot_decisions_and_incidents_dispatch_fcm_via_hubbot(self) -> None:
        """#379 parity for FCM: muted bot decisions/outages ring once under HubBot; normal chat and HubBot=off stay silent."""
        sa_json = _generate_ephemeral_service_account_json("test-fcm-379")
        capture_dir = tempfile.TemporaryDirectory()
        log_path = Path(capture_dir.name) / "fcm_calls.ndjson"
        preload_path = Path(capture_dir.name) / "intercept_fcm.ts"
        preload_path.write_text(
            f"""
import {{ appendFileSync }} from "node:fs";
const LOG_PATH = {json.dumps(str(log_path))};
const origFetch = globalThis.fetch;
globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {{
  const url = String(input);
  if (url === "https://oauth2.googleapis.com/token") {{
    return new Response(JSON.stringify({{ access_token: "mock-fcm-token", expires_in: 3600 }}), {{
      status: 200,
      headers: {{ "Content-Type": "application/json" }},
    }});
  }}
  if (url.startsWith("https://fcm.googleapis.com/")) {{
    appendFileSync(LOG_PATH, String(init?.body ?? "{{}}") + "\\n", "utf8");
    return new Response(JSON.stringify({{ name: "projects/test-fcm-379/messages/mock" }}), {{ status: 200 }});
  }}
  return origFetch(input, init);
}}) as typeof fetch;
""",
            encoding="utf-8",
        )
        proc, base_url, db_path, tmpdir = self._start_broker(
            {"FCM_SERVICE_ACCOUNT_JSON": sa_json},
            preload_path=preload_path,
        )

        def read_fcm_calls() -> list[dict]:
            if not log_path.exists():
                return []
            lines = [ln.strip() for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            return [json.loads(ln)["message"] for ln in lines]

        def wait_for_count(expected: int, timeout: float = 3.0) -> list[dict]:
            deadline = time.time() + timeout
            while time.time() < deadline:
                calls = read_fcm_calls()
                if len(calls) >= expected:
                    return calls
                time.sleep(0.05)
            return read_fcm_calls()

        try:
            st, _ = self._req(base_url, "POST", "/api/push/fcm/register", {
                "device_id": "fcm-379-dev",
                "token": "fcm-379-tok",
                "privacy_mode": "preview",
            })
            self.assertEqual(st, 201)
            st, human = self._req(base_url, "POST", "/api/peers", {"id": "ceo379", "role": "human", "alias": "CEO"})
            self.assertEqual(st, 201)
            st, muted_bot = self._req(base_url, "POST", "/api/peers", {"id": "muted379", "role": "worker", "alias": "MutedBot"})
            self.assertEqual(st, 201)
            st, _ = self._req(base_url, "PATCH", f"/api/peers/{muted_bot['id']}", {"notify_mode": "off"})
            self.assertEqual(st, 200)
            st, _ = self._req(base_url, "PATCH", "/api/peers/hubbot", {"notify_mode": "decisions"})
            self.assertEqual(st, 200)

            # Even with a recent human message in the muted bot's room, shouldHubBotFrontCard routes via HubBot.
            st, _ = self._req(base_url, "POST", "/send-message", {
                "from_id": human["id"],
                "to_id": muted_bot["id"],
                "text": "안녕",
            })
            self.assertIn(st, (200, 201))

            # 1a) Muted bot decision card (POST /api/approvals) -> 1x FCM approval push under HubBot.
            st, appr = self._req(base_url, "POST", "/api/approvals", {
                "requester_id": muted_bot["id"],
                "target_human_id": human["id"],
                "title": "배포 승인",
                "summary": "muted bot decision",
            })
            self.assertEqual(st, 201)
            appr_id = str(appr["approval"]["id"])
            calls = wait_for_count(1)
            self.assertEqual(len(calls), 1, f"expected 1 FCM call for approval, got {calls}")
            self.assertNotIn("notification", calls[0])
            self.assertEqual(calls[0]["android"]["priority"], "HIGH")
            self.assertEqual(calls[0]["data"]["type"], "approval")
            self.assertEqual(calls[0]["data"]["approval_id"], appr_id)
            self.assertEqual(calls[0]["data"]["room_id"], f"approval:{appr_id}")
            self.assertEqual(calls[0]["data"]["message_id"], str(appr["approval"]["relay_message_id"]))
            self.assertEqual(calls[0]["data"]["revision"], "1")
            self.assertIn("허브봇", calls[0]["data"].get("title", ""))
            self.assertIn("MutedBot", calls[0]["data"].get("body", ""))

            # 1b) Muted bot [승인요청] message -> 1x FCM approval push under HubBot (no duplicate message push).
            st, _ = self._req(base_url, "POST", "/send-message", {
                "from_id": muted_bot["id"],
                "to_id": human["id"],
                "text": "[승인요청] 예산 증액 확인\n100만원 추가 필요",
            })
            self.assertIn(st, (200, 201))
            calls = wait_for_count(2)
            time.sleep(0.2)
            calls = read_fcm_calls()
            self.assertEqual(len(calls), 2, f"expected exactly 1 FCM call for [승인요청], got {calls}")
            self.assertEqual(calls[1]["data"]["type"], "approval")
            self.assertEqual(calls[1]["data"]["revision"], "1")
            conn_chk = sqlite3.connect(db_path)
            try:
                sig_relay_id = conn_chk.execute(
                    "SELECT relay_message_id FROM human_approvals WHERE id = ?",
                    (int(calls[1]["data"]["approval_id"]),),
                ).fetchone()[0]
            finally:
                conn_chk.close()
            self.assertEqual(calls[1]["data"]["message_id"], str(sig_relay_id))
            self.assertIn("허브봇", calls[1]["data"].get("title", ""))

            # 2a) Muted bot [장애] -> 1x FCM incident_open push under HubBot.
            st, _ = self._req(base_url, "POST", "/send-message", {
                "from_id": muted_bot["id"],
                "to_id": human["id"],
                "text": "[장애] fcm-muted-db\n응답 없음",
            })
            self.assertIn(st, (200, 201))
            calls = wait_for_count(3)
            time.sleep(0.2)
            calls = read_fcm_calls()
            self.assertEqual(len(calls), 3, f"expected 1 FCM call for [장애], got {calls}")
            self.assertEqual(calls[2]["data"]["type"], "incident_open")
            self.assertEqual(calls[2]["data"]["room_id"], "direct:hubbot")
            self.assertIn("허브봇", calls[2]["data"].get("title", ""))
            self.assertIn("MutedBot", calls[2]["data"].get("body", ""))

            # 2b) Muted bot [장애해소] -> 1x FCM incident_resolve push under HubBot.
            st, _ = self._req(base_url, "POST", "/send-message", {
                "from_id": muted_bot["id"],
                "to_id": human["id"],
                "text": "[장애해소] fcm-muted-db\n정상 복구",
            })
            self.assertIn(st, (200, 201))
            calls = wait_for_count(4)
            time.sleep(0.2)
            calls = read_fcm_calls()
            self.assertEqual(len(calls), 4, f"expected 1 FCM call for [장애해소], got {calls}")
            self.assertEqual(calls[3]["data"]["type"], "incident_resolve")
            self.assertEqual(calls[3]["data"]["room_id"], "direct:hubbot")
            self.assertIn("허브봇", calls[3]["data"].get("title", ""))
            self.assertIn("MutedBot", calls[3]["data"].get("body", ""))

            # 3) Muted bot normal message -> 0 additional FCM pushes.
            st, _ = self._req(base_url, "POST", "/send-message", {
                "from_id": muted_bot["id"],
                "to_id": human["id"],
                "text": "일반 채팅 메시지 (무음이어야 함)",
            })
            self.assertIn(st, (200, 201))
            time.sleep(0.3)
            self.assertEqual(len(read_fcm_calls()), 4, "muted bot normal message must not trigger FCM")

            # 4) HubBot off + muted bot -> 0 additional FCM pushes for approval, [승인요청], [장애], [장애해소], normal chat.
            st, _ = self._req(base_url, "PATCH", "/api/peers/hubbot", {"notify_mode": "off"})
            self.assertEqual(st, 200)
            st, silent_appr = self._req(base_url, "POST", "/api/approvals", {
                "requester_id": muted_bot["id"],
                "target_human_id": human["id"],
                "title": "무음 승인",
                "summary": "hubbot off",
            })
            self.assertEqual(st, 201)
            for txt in (
                "[승인요청] 무음 신호\n안 울려야 함",
                "[장애] fcm-both-off\n안 울려야 함",
                "[장애해소] fcm-both-off\n안 울려야 함",
                "둘 다 꺼짐 일반 채팅",
            ):
                st, _ = self._req(base_url, "POST", "/send-message", {
                    "from_id": muted_bot["id"],
                    "to_id": human["id"],
                    "text": txt,
                })
                self.assertIn(st, (200, 201))
            time.sleep(0.3)
            self.assertEqual(len(read_fcm_calls()), 4, "HubBot off + muted bot must send 0 FCM pushes")

            conn = sqlite3.connect(db_path)
            try:
                silent_claims = conn.execute(
                    "SELECT COUNT(*) FROM escalation_dispatches WHERE object_key = ?",
                    (f"approval:{silent_appr['approval']['id']}",),
                ).fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(silent_claims, 0)
        finally:
            self._stop_broker(proc, tmpdir)
            capture_dir.cleanup()

    def test_decision_alert_emits_fcm_type_decision_and_approval_revision(self) -> None:
        """[결정필요]/decision emits data.type='decision' (body-free in minimal) and approval carries relay_message_id + revision."""
        sa_json = _generate_ephemeral_service_account_json("test-fcm-dec")
        capture_dir = tempfile.TemporaryDirectory()
        log_path = Path(capture_dir.name) / "fcm_calls.ndjson"
        preload_path = Path(capture_dir.name) / "intercept_fcm.ts"
        preload_path.write_text(
            f"""
import {{ appendFileSync }} from "node:fs";
const LOG_PATH = {json.dumps(str(log_path))};
const origFetch = globalThis.fetch;
globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {{
  const url = String(input);
  if (url === "https://oauth2.googleapis.com/token") {{
    return new Response(JSON.stringify({{ access_token: "mock-dec-token", expires_in: 3600 }}), {{
      status: 200,
      headers: {{ "Content-Type": "application/json" }},
    }});
  }}
  if (url.startsWith("https://fcm.googleapis.com/")) {{
    appendFileSync(LOG_PATH, String(init?.body ?? "{{}}") + "\\n", "utf8");
    return new Response(JSON.stringify({{ name: "projects/test-fcm-dec/messages/mock" }}), {{ status: 200 }});
  }}
  return origFetch(input, init);
}}) as typeof fetch;
""",
            encoding="utf-8",
        )
        proc, base_url, db_path, tmpdir = self._start_broker(
            {"FCM_SERVICE_ACCOUNT_JSON": sa_json},
            preload_path=preload_path,
        )

        def read_fcm_calls() -> list[dict]:
            if not log_path.exists():
                return []
            lines = [ln.strip() for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            return [json.loads(ln)["message"] for ln in lines]

        def wait_for_count(expected: int, timeout: float = 3.0) -> list[dict]:
            deadline = time.time() + timeout
            while time.time() < deadline:
                calls = read_fcm_calls()
                if len(calls) >= expected:
                    return calls
                time.sleep(0.05)
            return read_fcm_calls()

        try:
            # Default privacy_mode is minimal -> no title/body sent to Google.
            st, reg = self._req(base_url, "POST", "/api/push/fcm/register", {
                "device_id": "fcm-dec-dev",
                "token": "fcm-dec-tok",
            })
            self.assertEqual(st, 201)
            self.assertEqual(reg["privacy_mode"], "minimal")
            st, human = self._req(base_url, "POST", "/api/peers", {"id": "ceodec", "role": "human", "alias": "CEO"})
            self.assertEqual(st, 201)
            st, bot = self._req(base_url, "POST", "/api/peers", {"id": "botdec", "role": "worker", "alias": "DecBot"})
            self.assertEqual(st, 201)
            st, _ = self._req(base_url, "PATCH", "/api/peers/hubbot", {"notify_mode": "decisions"})
            self.assertEqual(st, 200)

            # 1) HubBot decision_needed message emits data.type == "decision" with no title/body in minimal.
            st, dec_msg = self._req(base_url, "POST", "/api/hubbot/internal/post", {
                "text": "[결정필요] 내일 배포 일정 확정 부탁드립니다. 비밀 내용 포함",
                "to_id": human["id"],
                "decision_needed": True,
                "proactive": True,
            })
            self.assertEqual(st, 200)
            calls = wait_for_count(1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["data"]["type"], "decision")
            self.assertEqual(calls[0]["data"]["message_id"], str(dec_msg["message_id"]))
            self.assertNotIn("title", calls[0]["data"])
            self.assertNotIn("body", calls[0]["data"])
            self.assertNotIn("notification", calls[0])

            # 2) Approval emits relay_message_id and revision="1", and re-escalation at revision=2 emits revision="2".
            st, appr = self._req(base_url, "POST", "/api/approvals", {
                "requester_id": bot["id"],
                "target_human_id": human["id"],
                "title": "리비전 테스트 승인",
                "summary": "rev 1",
            })
            self.assertEqual(st, 201)
            appr_id = appr["approval"]["id"]
            relay_id = appr["approval"]["relay_message_id"]
            calls = wait_for_count(2)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[1]["data"]["type"], "approval")
            self.assertEqual(calls[1]["data"]["approval_id"], str(appr_id))
            self.assertEqual(calls[1]["data"]["message_id"], str(relay_id))
            self.assertEqual(calls[1]["data"]["revision"], "1")
            self.assertEqual(calls[1]["data"]["tag"], f"approval-{appr_id}-r1")
            self.assertNotIn("title", calls[1]["data"])
            self.assertNotIn("body", calls[1]["data"])

            # Verify payload helper emits revision="2" and type="decision" cleanly in minimal mode.
            unit_check = subprocess.run(
                [
                    "bun",
                    "-e",
                    r"""
import { buildFcmDataPayload } from "./broker/fcm_push.ts";
const rev2 = buildFcmDataPayload(
  { hub_id: "default", privacy_mode: "minimal" },
  { type: "approval", approval_id: 7, message_id: 99, revision: 2, title: "SECRET", body: "SECRET", tag: "approval-7-r2" },
  "2026-12-26T00:00:00.000Z",
);
const dec = buildFcmDataPayload(
  { hub_id: "default", privacy_mode: "minimal" },
  { type: "decision", kind: "decision", message_id: 100, title: "SECRET", body: "SECRET" },
  "2026-12-26T00:00:00.000Z",
);
console.log(JSON.stringify({ rev2, dec }));
""",
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(unit_check.returncode, 0, unit_check.stderr)
            payload_res = json.loads(unit_check.stdout.strip())
            self.assertEqual(payload_res["rev2"]["revision"], "2")
            self.assertEqual(payload_res["rev2"]["message_id"], "99")
            self.assertNotIn("title", payload_res["rev2"])
            self.assertNotIn("body", payload_res["rev2"])
            self.assertEqual(payload_res["dec"]["type"], "decision")
            self.assertNotIn("title", payload_res["dec"])
            self.assertNotIn("body", payload_res["dec"])
        finally:
            self._stop_broker(proc, tmpdir)
            capture_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
