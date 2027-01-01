// PWA Web Push: zero-dependency RFC 8291 (aes128gcm) payload encryption and
// RFC 8292 VAPID auth, plus the push subscription store. Owns the cached VAPID
// key pair. The SQLite handle is injected via WebPushDeps so this module never
// imports the broker directly.

import type { Database } from "bun:sqlite";
import {
  createCipheriv,
  createECDH,
  createHmac,
  createPrivateKey,
  createSign,
  generateKeyPairSync,
  randomBytes,
  type KeyObject,
} from "node:crypto";

import { RequestValidationError, assertPublicHttpUrl } from "./link_preview";

export interface WebPushDeps {
  db: Database;
}

export function createWebPushModule(deps: WebPushDeps) {
  const { db } = deps;
  const hasDeliveryStateCol = (() => {
    try {
      const cols = db.query("PRAGMA table_info(messages)").all() as Array<{ name: string }>;
      return cols.some((c) => c.name === "delivery_state");
    } catch {
      return false;
    }
  })();

  // --- PWA Service Worker & Zero-Dependency Web Push (RFC 8291 aes128gcm + RFC 8292 VAPID) ---

  const VAPID_SUBJECT = (process.env.CLAUDE_PEERS_VAPID_SUBJECT ?? "https://github.com/insightflo/peers-bridge").trim();

  interface VapidKeyPair {
    publicKeyB64Url: string;
    privateKey: KeyObject;
  }

  let cachedVapidKeys: VapidKeyPair | null = null;

  function getOrCreateVapidKeys(): VapidKeyPair {
    if (cachedVapidKeys) return cachedVapidKeys;
    const pubRow = db.query("SELECT value FROM hub_settings WHERE key = 'vapid_public_key'").get() as { value: string } | null;
    const privRow = db.query("SELECT value FROM hub_settings WHERE key = 'vapid_private_jwk'").get() as { value: string } | null;
    if (pubRow?.value && privRow?.value) {
      try {
        const privateKey = createPrivateKey({ key: JSON.parse(privRow.value), format: "jwk" });
        cachedVapidKeys = { publicKeyB64Url: pubRow.value, privateKey };
        return cachedVapidKeys;
      } catch {
        // Regenerate below if stored key was corrupted.
      }
    }
    const { publicKey, privateKey } = generateKeyPairSync("ec", { namedCurve: "prime256v1" });
    const jwkPub = publicKey.export({ format: "jwk" }) as { x: string; y: string };
    const jwkPriv = privateKey.export({ format: "jwk" });
    const rawPub = Buffer.concat([
      Buffer.from([0x04]),
      Buffer.from(jwkPub.x, "base64url"),
      Buffer.from(jwkPub.y, "base64url"),
    ]);
    const publicKeyB64Url = rawPub.toString("base64url");
    db.run(
      "INSERT INTO hub_settings (key, value) VALUES ('vapid_public_key', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
      [publicKeyB64Url],
    );
    db.run(
      "INSERT INTO hub_settings (key, value) VALUES ('vapid_private_jwk', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
      [JSON.stringify(jwkPriv)],
    );
    cachedVapidKeys = { publicKeyB64Url, privateKey };
    return cachedVapidKeys;
  }

  function hkdfExtract(salt: Buffer, ikm: Buffer): Buffer {
    return createHmac("sha256", salt).update(ikm).digest();
  }

  function hkdfExpand(prk: Buffer, info: Buffer, len: number): Buffer {
    return createHmac("sha256", prk)
      .update(Buffer.concat([info, Buffer.from([1])]))
      .digest()
      .subarray(0, len);
  }

  function decodeBase64Flexible(raw: string): Buffer {
    const norm = raw.trim().replace(/-/g, "+").replace(/_/g, "/");
    const pad = norm.length % 4 === 0 ? "" : "=".repeat(4 - (norm.length % 4));
    return Buffer.from(norm + pad, "base64");
  }

  function encryptWebPushPayload(plaintext: Buffer, uaPublicB64: string, authB64: string): Buffer {
    const uaPub = decodeBase64Flexible(uaPublicB64);
    const authSecret = decodeBase64Flexible(authB64);
    if (uaPub.length !== 65 || uaPub[0] !== 0x04) {
      throw new RequestValidationError("Invalid p256dh subscription key");
    }
    if (authSecret.length !== 16) {
      throw new RequestValidationError("Invalid auth subscription secret");
    }
    const ecdh = createECDH("prime256v1");
    ecdh.generateKeys();
    const asPub = ecdh.getPublicKey();
    const sharedSecret = ecdh.computeSecret(uaPub);
    const prkKey = hkdfExtract(authSecret, sharedSecret);
    const keyInfo = Buffer.concat([Buffer.from("WebPush: info\0", "ascii"), uaPub, asPub]);
    const ikm = hkdfExpand(prkKey, keyInfo, 32);
    const salt = randomBytes(16);
    const prk = hkdfExtract(salt, ikm);
    const cek = hkdfExpand(prk, Buffer.from("Content-Encoding: aes128gcm\0", "ascii"), 16);
    const nonce = hkdfExpand(prk, Buffer.from("Content-Encoding: nonce\0", "ascii"), 12);

    const padded = Buffer.concat([plaintext, Buffer.from([0x02])]);
    const cipher = createCipheriv("aes-128-gcm", cek, nonce);
    const ciphertext = Buffer.concat([cipher.update(padded), cipher.final()]);
    const authTag = cipher.getAuthTag();
    const rs = Buffer.alloc(4);
    rs.writeUInt32BE(4096, 0);
    return Buffer.concat([salt, rs, Buffer.from([asPub.length]), asPub, ciphertext, authTag]);
  }

  function createVapidAuthHeader(endpointOrigin: string, keys: VapidKeyPair): string {
    const header = Buffer.from(JSON.stringify({ typ: "JWT", alg: "ES256" })).toString("base64url");
    const claims = Buffer.from(JSON.stringify({
      aud: endpointOrigin,
      exp: Math.floor(Date.now() / 1000) + 12 * 3600,
      sub: VAPID_SUBJECT,
    })).toString("base64url");
    const signingInput = `${header}.${claims}`;
    const sig = createSign("SHA256").update(signingInput).sign({ key: keys.privateKey, dsaEncoding: "ieee-p1363" });
    return `vapid t=${signingInput}.${sig.toString("base64url")}, k=${keys.publicKeyB64Url}`;
  }

  async function assertPushEndpointUrl(rawEndpoint: string): Promise<URL> {
    if (process.env.CLAUDE_PEERS_ALLOW_LOCAL_PUSH === "1") {
      let parsed: URL;
      try { parsed = new URL(rawEndpoint); } catch { throw new RequestValidationError("Invalid push endpoint URL"); }
      if (parsed.protocol === "http:" || parsed.protocol === "https:") return parsed;
      throw new RequestValidationError("Invalid push endpoint protocol");
    }
    const parsed = await assertPublicHttpUrl(rawEndpoint);
    if (parsed.protocol !== "https:") {
      throw new RequestValidationError("Push endpoint must use https");
    }
    return parsed;
  }

  interface PushSubscriptionRow {
    endpoint: string;
    p256dh: string;
    auth: string;
    label: string;
  }

  async function savePushSubscription(body: Record<string, unknown>): Promise<{ ok: true; count: number }> {
    const sub = (body.subscription && typeof body.subscription === "object" && !Array.isArray(body.subscription))
      ? (body.subscription as Record<string, unknown>)
      : body;
    const endpoint = typeof sub.endpoint === "string" ? sub.endpoint.trim() : "";
    const keys = (sub.keys && typeof sub.keys === "object" && !Array.isArray(sub.keys))
      ? (sub.keys as Record<string, unknown>)
      : {};
    const p256dh = typeof keys.p256dh === "string" ? keys.p256dh.trim() : "";
    const auth = typeof keys.auth === "string" ? keys.auth.trim() : "";
    const label = typeof body.label === "string" ? body.label.trim().slice(0, 120) : "";
    if (!endpoint || !p256dh || !auth) {
      throw new RequestValidationError("endpoint, keys.p256dh, and keys.auth are required");
    }
    await assertPushEndpointUrl(endpoint);
    // Validate key byte lengths immediately before storing.
    const pubBuf = decodeBase64Flexible(p256dh);
    const authBuf = decodeBase64Flexible(auth);
    if (pubBuf.length !== 65 || pubBuf[0] !== 0x04) throw new RequestValidationError("Invalid p256dh key length");
    if (authBuf.length !== 16) throw new RequestValidationError("Invalid auth secret length");
    const now = new Date().toISOString();
    db.run(
      `INSERT INTO push_subscriptions (endpoint, p256dh, auth, label, created_at, updated_at)
       VALUES (?, ?, ?, ?, ?, ?)
       ON CONFLICT(endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth, label = excluded.label, updated_at = excluded.updated_at`,
      [endpoint, p256dh, auth, label, now, now],
    );
    const count = (db.query("SELECT COUNT(*) AS n FROM push_subscriptions").get() as { n: number }).n;
    return { ok: true, count };
  }

  function removePushSubscription(endpoint: string): { ok: true; count: number } {
    const clean = endpoint.trim();
    if (clean) db.run("DELETE FROM push_subscriptions WHERE endpoint = ?", [clean]);
    const count = (db.query("SELECT COUNT(*) AS n FROM push_subscriptions").get() as { n: number }).n;
    return { ok: true, count };
  }

  interface PushNotificationPayload {
    title: string;
    body: string;
    url?: string;
    tag?: string;
    kind?: string;
    badge?: number;
  }

  function countHumanUnreadMessages(): number {
    try {
      const activeClause = hasDeliveryStateCol
        ? "AND COALESCE(m.delivery_state, '') NOT IN ('quarantined_expired', 'quarantined_overflow', 'dismissed')"
        : "";
      const row = db.query(
        `SELECT COUNT(*) AS n
           FROM messages m
          WHERE m.delivered = 0
            ${activeClause}
            AND (
              m.to_id = 'dashboard'
              OR m.to_id IN (SELECT id FROM peers WHERE LOWER(COALESCE(role, '')) = 'human')
            )`,
      ).get() as { n: number } | null;
      return Number(row?.n ?? 0) || 0;
    } catch {
      return 0;
    }
  }

  async function sendWebPushToAll(payload: PushNotificationPayload): Promise<{ sent: number; failed: number; pruned: number }> {
    const subs = db.query("SELECT endpoint, p256dh, auth, label FROM push_subscriptions").all() as PushSubscriptionRow[];
    if (!subs.length) return { sent: 0, failed: 0, pruned: 0 };
    const vapid = getOrCreateVapidKeys();
    const badgeCount = typeof payload.badge === "number" && Number.isFinite(payload.badge)
      ? Math.max(0, Math.floor(payload.badge))
      : countHumanUnreadMessages();
    const plaintext = Buffer.from(JSON.stringify({
      title: payload.title.slice(0, 100),
      body: payload.body.slice(0, 220),
      url: payload.url ?? "/dashboard",
      tag: payload.tag ?? "peers-bridge",
      kind: payload.kind ?? "message",
      badge: badgeCount,
    }), "utf8");

    let sent = 0;
    let failed = 0;
    let pruned = 0;
    await Promise.all(subs.map(async (sub) => {
      try {
        const targetUrl = await assertPushEndpointUrl(sub.endpoint);
        const encrypted = encryptWebPushPayload(plaintext, sub.p256dh, sub.auth);
        const authHeader = createVapidAuthHeader(targetUrl.origin, vapid);
        const resp = await fetch(targetUrl.toString(), {
          method: "POST",
          signal: AbortSignal.timeout(10_000),
          headers: {
            "Authorization": authHeader,
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": "86400",
            "Urgency": "normal",
          },
          body: new Uint8Array(encrypted),
        });
        if (resp.status === 404 || resp.status === 410) {
          db.run("DELETE FROM push_subscriptions WHERE endpoint = ?", [sub.endpoint]);
          pruned += 1;
        } else if (resp.ok) {
          sent += 1;
        } else {
          failed += 1;
        }
      } catch {
        failed += 1;
      }
    }));
    return { sent, failed, pruned };
  }

  return {
    getOrCreateVapidKeys,
    savePushSubscription,
    removePushSubscription,
    sendWebPushToAll,
  };
}
