// Telephony webhook + configuration subsystem, extracted verbatim from
// broker.remote-hub.ts (Broker Phase 1A). Runtime dependencies — the SQLite
// handle and broker.remote-hub.ts helpers — are injected via TelephonyDeps so
// this module never imports the broker directly.

import { randomBytes, timingSafeEqual } from "node:crypto";
import type { Database } from "bun:sqlite";

import { RequestValidationError } from "./link_preview";
import { canDispatchNotify, type NotifyMode } from "./notify_policy";

// Structural subsets of broker.remote-hub.ts shapes used by this module.
type Controller = ReadableStreamDefaultController<Uint8Array>;
type MessageRow = { id: number } & Record<string, unknown>;
export type PeerWithAlias = {
  id: string;
  alias: string | null;
  role: string;
};

export interface TelephonyDeps {
  db: Database;
  hubToken: string;
  validToken: (candidate: string) => boolean;
  verifyCloudflareAccess: (req: Request) => Promise<string | null>;
  /** The auth gate already resolved this request to the hub operator. */
  isHubAuthenticated: (req: Request) => boolean;
  getAllowedMcpHosts: () => string[];
  inferPublicOrigin: (req: Request, url: URL) => string;
  insertMessageRow: (
    fromId: string,
    toId: string,
    text: string,
    fromAlias: string | null,
    fromKind: string,
    attachments: unknown[],
    roomId: string | null,
    replyToId: number | null,
  ) => number;
  selectMessageById: { get(id: number): unknown };
  toMessage: (row: any) => unknown;
  event: (name: string, data: unknown) => string;
  push: (controller: Controller, data: string) => boolean;
  alertSubscribers: Set<Controller>;
  dispatchAlertMessage?: (params: {
    messageId: number;
    roomId: string | null;
    kind: string;
    emitForeground?: boolean;
  }) => { message_id: number; room_id: string | null };
  emitForegroundAlertEvent?: (messageId: number, roomId: string | null) => void;
  isPeerNotifyMuted: (peerId: string) => boolean;
  getPeerNotifyMode?: (peerId: string) => NotifyMode;
  notifyMessage: (peerId: string, messageId: number) => void;
  sendWebPushToAll: (payload: {
    title: string;
    body: string;
    url?: string;
    tag?: string;
    kind?: string;
    badge?: number;
  }) => Promise<{ sent: number; failed: number; pruned: number }>;
  dispatchPushToAll?: (payload: {
    title: string;
    body: string;
    url?: string;
    route?: string;
    tag?: string;
    kind?: string;
    type?: "message" | "approval" | "decision" | "task_review" | "schedule_escalation" | "incident_open" | "incident_resolve" | "test";
    badge?: number;
    hub_id?: string;
    room_id?: string | null;
    message_id?: string | number | null;
    approval_id?: string | number | null;
    task_id?: string | number | null;
    schedule_id?: string | number | null;
    revision?: string | number | null;
  }) => Promise<unknown>;
  normalizeRoomId: (value: unknown) => string | null;
  resolvePeer: (address: string) => PeerWithAlias | null;
  resolveRecipient: (address: string) => PeerWithAlias | null;
  resolvePrimaryHumanRecipient: () => PeerWithAlias;
  saveVoiceTranscriptPayload: (
    body: Record<string, unknown>,
    ownerScope?: string,
  ) => { status: number; payload: Record<string, unknown> };
  voiceOwnerScope: (source: string, roomId: string, recipientId?: string | null) => string;
  utf8Bytes: (value: string) => number;
}

export function constantTimeStringEqual(candidate: string, expected: string): boolean {
  const candidateBuf = Buffer.from(candidate, "utf8");
  const expectedBuf = Buffer.from(expected, "utf8");
  if (candidateBuf.length !== expectedBuf.length) return false;
  return timingSafeEqual(candidateBuf, expectedBuf);
}

export function bearerTokenFromRequest(req: Request): string {
  const auth = req.headers.get("Authorization") ?? "";
  return auth.startsWith("Bearer ") ? auth.slice(7) : "";
}


export function createTelephonyModule(deps: TelephonyDeps) {
  const {
    db,
    hubToken: HUB_TOKEN,
    validToken,
    verifyCloudflareAccess,
    isHubAuthenticated,
    getAllowedMcpHosts,
    inferPublicOrigin,
    insertMessageRow,
    selectMessageById,
    toMessage,
    event,
    push,
    alertSubscribers,
    dispatchAlertMessage,
    emitForegroundAlertEvent,
    isPeerNotifyMuted,
    getPeerNotifyMode,
    notifyMessage,
    sendWebPushToAll,
    dispatchPushToAll,
    normalizeRoomId,
    resolvePeer,
    resolveRecipient,
    resolvePrimaryHumanRecipient,
    saveVoiceTranscriptPayload,
    voiceOwnerScope,
    utf8Bytes,
  } = deps;

type TelephonySecretSource = "hub_settings" | "env" | "none";

interface TelephonyConfigStored {
  enabled: boolean;
  save_call_transcripts: boolean;
  webhook_secret: string;
  default_peer_id: string;
  max_per_hour: number;
  allowed_numbers: string[];
  updated_at: string;
}

interface EffectiveTelephonyConfig extends TelephonyConfigStored {
  hasStoredRow: boolean;
  secret_source: TelephonySecretSource;
}

const TELEPHONY_SETTINGS_KEY = "telephony_config";
const TELEPHONY_DEFAULT_MAX_PER_HOUR = 60;
const TELEPHONY_TEST_DEFAULT_SUMMARY = "테스트 통화 요약 알림입니다. 전화·문자(010) 연동이 정상 작동 중입니다.";

function clampTelephonyMaxPerHour(raw: unknown, fallback = TELEPHONY_DEFAULT_MAX_PER_HOUR): number {
  const parsed = typeof raw === "number"
    ? raw
    : typeof raw === "string" && raw.trim()
      ? Number(raw)
      : Number.NaN;
  if (!Number.isFinite(parsed)) return fallback;
  return Math.min(1000, Math.max(1, Math.floor(parsed)));
}

function telephonySingleLineWithoutClip(value: string): string {
  return value.replace(/[\x00-\x1f\x7f]/g, " ").replace(/\s+/g, " ").trim();
}

function telephonyStringLength(value: string): number {
  return Array.from(value).length;
}

function normalizeStoredTelephonyAllowedNumbers(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const out: string[] = [];
  const seen = new Set<string>();
  for (const entry of value) {
    if (typeof entry !== "string") continue;
    const cleaned = sanitizeTelephonySingleLine(entry, 40);
    if (!cleaned || seen.has(cleaned)) continue;
    seen.add(cleaned);
    out.push(cleaned);
    if (out.length >= 100) break;
  }
  return out;
}

function parseTelephonyAllowedNumbersInput(value: unknown): string[] {
  if (!Array.isArray(value)) {
    throw new RequestValidationError("allowed_numbers must be an array of strings");
  }
  const out: string[] = [];
  const seen = new Set<string>();
  for (const entry of value) {
    if (typeof entry !== "string") {
      throw new RequestValidationError("allowed_numbers entries must be strings");
    }
    const cleaned = telephonySingleLineWithoutClip(entry);
    if (!cleaned) continue;
    if (telephonyStringLength(cleaned) > 40) {
      throw new RequestValidationError("allowed_numbers entries must be at most 40 characters");
    }
    if (seen.has(cleaned)) continue;
    seen.add(cleaned);
    out.push(cleaned);
    if (out.length > 100) {
      throw new RequestValidationError("allowed_numbers must contain at most 100 entries");
    }
  }
  return out;
}

function emptyStoredTelephonyConfig(): TelephonyConfigStored {
  return {
    enabled: false,
    save_call_transcripts: false,
    webhook_secret: "",
    default_peer_id: "",
    max_per_hour: TELEPHONY_DEFAULT_MAX_PER_HOUR,
    allowed_numbers: [],
    updated_at: "",
  };
}

function readStoredTelephonyConfig(): { hasStoredRow: boolean; stored: TelephonyConfigStored } {
  const row = db.query("SELECT value FROM hub_settings WHERE key = ?").get(TELEPHONY_SETTINGS_KEY) as { value: string } | null;
  if (!row) return { hasStoredRow: false, stored: emptyStoredTelephonyConfig() };
  let parsed: unknown = null;
  try {
    parsed = JSON.parse(row.value);
  } catch {
    parsed = null;
  }
  const obj = parsed && typeof parsed === "object" && !Array.isArray(parsed)
    ? parsed as Record<string, unknown>
    : {};
  return {
    hasStoredRow: true,
    stored: {
      enabled: obj.enabled === true,
      save_call_transcripts: obj.save_call_transcripts === true,
      webhook_secret: typeof obj.webhook_secret === "string" ? obj.webhook_secret.trim() : "",
      default_peer_id: sanitizeTelephonySingleLine(obj.default_peer_id, 64),
      max_per_hour: clampTelephonyMaxPerHour(obj.max_per_hour),
      allowed_numbers: normalizeStoredTelephonyAllowedNumbers(obj.allowed_numbers),
      updated_at: typeof obj.updated_at === "string" ? obj.updated_at : "",
    },
  };
}

function getEffectiveTelephonyConfig(): EffectiveTelephonyConfig {
  const envSecret = (process.env.PEERS_TELEPHONY_WEBHOOK_SECRET ?? "").trim();
  const envPeerId = (process.env.PEERS_TELEPHONY_PEER_ID ?? "").trim();
  const envMaxPerHour = telephonyMaxPerHour();
  const { hasStoredRow, stored } = readStoredTelephonyConfig();
  if (hasStoredRow) {
    return {
      hasStoredRow: true,
      enabled: stored.enabled,
      save_call_transcripts: stored.save_call_transcripts === true,
      webhook_secret: stored.webhook_secret || envSecret,
      secret_source: stored.webhook_secret ? "hub_settings" : (envSecret ? "env" : "none"),
      default_peer_id: stored.default_peer_id || envPeerId,
      max_per_hour: stored.max_per_hour,
      allowed_numbers: [...stored.allowed_numbers],
      updated_at: stored.updated_at,
    };
  }
  return {
    hasStoredRow: false,
    enabled: envSecret.length > 0,
    save_call_transcripts: false,
    webhook_secret: envSecret,
    secret_source: envSecret ? "env" : "none",
    default_peer_id: envPeerId,
    max_per_hour: envMaxPerHour || TELEPHONY_DEFAULT_MAX_PER_HOUR,
    allowed_numbers: [],
    updated_at: "",
  };
}

function maskTelephonySecret(secret: string): string {
  if (!secret) return "";
  if (secret.length >= 10) return `${secret.slice(0, 4)}••••${secret.slice(-4)}`;
  return "••••";
}

function publicTelephonyConfig(req: Request, url: URL) {
  const effective = getEffectiveTelephonyConfig();
  const origin = inferPublicOrigin(req, url);
  pruneTelephonyDeliveryWindow(Date.now());
  return {
    enabled: effective.enabled,
    save_call_transcripts: effective.save_call_transcripts === true,
    configured: Boolean(effective.webhook_secret),
    has_secret: Boolean(effective.webhook_secret),
    secret_masked: maskTelephonySecret(effective.webhook_secret),
    secret_source: effective.secret_source,
    webhook_url: `${origin}/api/webhooks/telephony`,
    mcp_url: `${origin}/mcp`,
    default_peer_id: effective.default_peer_id,
    max_per_hour: effective.max_per_hour,
    allowed_numbers: [...effective.allowed_numbers],
    mcp_allowed_hosts_configured: getAllowedMcpHosts().length > 0,
    deliveries_last_hour: telephonyDeliveryTimestamps.length,
    updated_at: effective.updated_at,
  };
}

function telephonyJsonResponse(body: unknown, init?: ResponseInit): Response {
  const response = Response.json(body, init);
  response.headers.set("Cache-Control", "no-store");
  return response;
}

async function hasTelephonyManagementAuth(req: Request): Promise<boolean> {
  return isHubAuthenticated(req)
    || (HUB_TOKEN.length > 0 && validToken(bearerTokenFromRequest(req)))
    || Boolean(await verifyCloudflareAccess(req));
}

function writeStoredTelephonyConfig(config: TelephonyConfigStored): void {
  db.run(
    "INSERT INTO hub_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
    [TELEPHONY_SETTINGS_KEY, JSON.stringify(config)],
  );
}

async function handleGetTelephonyConfig(req: Request, url: URL): Promise<Response> {
  return telephonyJsonResponse(publicTelephonyConfig(req, url));
}

function parseTelephonyDefaultPeerInput(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value !== "string") {
    throw new RequestValidationError("default_peer_id must be a string");
  }
  const cleaned = telephonySingleLineWithoutClip(value);
  if (telephonyStringLength(cleaned) > 64) {
    throw new RequestValidationError("default_peer_id must be at most 64 characters");
  }
  return cleaned;
}

async function handlePutTelephonyConfig(req: Request, url: URL): Promise<Response> {
  if (!(await hasTelephonyManagementAuth(req))) {
    return telephonyJsonResponse({ error: "unauthorized" }, { status: 401 });
  }
  const body = await req.json();
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    throw new RequestValidationError("Expected a JSON object");
  }
  const payload = body as Record<string, unknown>;
  if ("enabled" in payload && typeof payload.enabled !== "boolean") {
    throw new RequestValidationError("enabled must be a boolean");
  }
  if ("save_call_transcripts" in payload && typeof payload.save_call_transcripts !== "boolean") {
    throw new RequestValidationError("save_call_transcripts must be a boolean");
  }
  if ("rotate_secret" in payload && typeof payload.rotate_secret !== "boolean") {
    throw new RequestValidationError("rotate_secret must be a boolean");
  }
  if ("max_per_hour" in payload && (typeof payload.max_per_hour !== "number" || !Number.isFinite(payload.max_per_hour))) {
    throw new RequestValidationError("max_per_hour must be a finite number");
  }

  const effective = getEffectiveTelephonyConfig();
  const { hasStoredRow, stored } = readStoredTelephonyConfig();
  const base: TelephonyConfigStored = hasStoredRow
    ? stored
    : {
        ...emptyStoredTelephonyConfig(),
        enabled: effective.enabled,
        max_per_hour: effective.max_per_hour,
      };
  const next: TelephonyConfigStored = {
    enabled: "enabled" in payload ? payload.enabled as boolean : base.enabled,
    save_call_transcripts: "save_call_transcripts" in payload ? payload.save_call_transcripts as boolean : base.save_call_transcripts === true,
    webhook_secret: base.webhook_secret,
    default_peer_id: "default_peer_id" in payload ? parseTelephonyDefaultPeerInput(payload.default_peer_id) : base.default_peer_id,
    max_per_hour: "max_per_hour" in payload ? clampTelephonyMaxPerHour(payload.max_per_hour) : base.max_per_hour,
    allowed_numbers: "allowed_numbers" in payload ? parseTelephonyAllowedNumbersInput(payload.allowed_numbers) : [...base.allowed_numbers],
    updated_at: new Date().toISOString(),
  };

  let revealedSecret = "";
  if (payload.rotate_secret === true) {
    next.webhook_secret = randomBytes(24).toString("hex");
    revealedSecret = next.webhook_secret;
  } else if (payload.enabled === true && !effective.webhook_secret) {
    next.webhook_secret = randomBytes(24).toString("hex");
    revealedSecret = next.webhook_secret;
  }

  writeStoredTelephonyConfig(next);
  return telephonyJsonResponse({
    ok: true,
    ...publicTelephonyConfig(req, url),
    ...(revealedSecret ? { webhook_secret: revealedSecret, secret_revealed: true } : {}),
  });
}

async function handleDeleteTelephonyConfig(req: Request, url: URL): Promise<Response> {
  if (!(await hasTelephonyManagementAuth(req))) {
    return telephonyJsonResponse({ error: "unauthorized" }, { status: 401 });
  }
  db.run("DELETE FROM hub_settings WHERE key = ?", [TELEPHONY_SETTINGS_KEY]);
  return telephonyJsonResponse({ ok: true, ...publicTelephonyConfig(req, url) });
}

async function handleRevealTelephonyConfig(req: Request): Promise<Response> {
  if (!(await hasTelephonyManagementAuth(req))) {
    return telephonyJsonResponse({ error: "unauthorized" }, { status: 401 });
  }
  const effective = getEffectiveTelephonyConfig();
  if (!effective.webhook_secret) {
    return telephonyJsonResponse({ ok: false, error: "not_configured" }, { status: 404 });
  }
  return telephonyJsonResponse({ ok: true, webhook_secret: effective.webhook_secret });
}

function normalizeTelephonyMatchKey(raw: string): string {
  const trimmed = raw.trim();
  if (/\p{L}/u.test(trimmed)) return trimmed.toLowerCase();
  const digits = trimmed.replace(/\D/g, "");
  if (digits.startsWith("82") && digits.length >= 10) return `0${digits.slice(2)}`;
  return digits;
}

function hasValidTelephonyWebhookSecret(req: Request, webhookSecret = getEffectiveTelephonyConfig().webhook_secret): boolean {
  if (!webhookSecret) return false;
  const candidates = [
    (req.headers.get("X-Telephony-Secret") ?? "").trim(),
    (req.headers.get("X-Webhook-Secret") ?? "").trim(),
    bearerTokenFromRequest(req).trim(),
  ];
  return candidates.some((candidate) => candidate.length > 0 && constantTimeStringEqual(candidate, webhookSecret));
}

const telephonyDeliveryTimestamps: number[] = [];
const TELEPHONY_RATE_WINDOW_MS = 60 * 60_000;

function telephonyMaxPerHour(): number {
  const raw = (process.env.PEERS_TELEPHONY_MAX_PER_HOUR ?? "").trim();
  const parsed = raw ? Number(raw) : 60;
  if (!Number.isFinite(parsed)) return 60;
  return Math.min(1000, Math.max(1, Math.floor(parsed)));
}

function pruneTelephonyDeliveryWindow(nowMs: number): void {
  const cutoff = nowMs - TELEPHONY_RATE_WINDOW_MS;
  while (telephonyDeliveryTimestamps.length && telephonyDeliveryTimestamps[0] <= cutoff) {
    telephonyDeliveryTimestamps.shift();
  }
}

function clipTelephonyText(value: string, maxLen: number): string {
  return Array.from(value).slice(0, maxLen).join("");
}

function sanitizeTelephonySingleLine(value: unknown, maxLen: number): string {
  if (typeof value !== "string") return "";
  const cleaned = value.replace(/[\x00-\x1f\x7f]/g, " ").replace(/\s+/g, " ").trim();
  return clipTelephonyText(cleaned, maxLen).trim();
}

function sanitizeTelephonyMultiline(value: unknown, maxLen: number): string {
  if (typeof value !== "string") return "";
  const cleaned = value
    .replace(/\r\n?/g, "\n")
    .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, " ")
    .trim();
  return clipTelephonyText(cleaned, maxLen).trim();
}

function firstTelephonyString(body: Record<string, unknown>, fields: string[], maxLen: number, multiline = false): string {
  for (const field of fields) {
    const cleaned = multiline
      ? sanitizeTelephonyMultiline(body[field], maxLen)
      : sanitizeTelephonySingleLine(body[field], maxLen);
    if (cleaned) return cleaned;
  }
  return "";
}

function maskTelephonyCounterparty(cleaned: string): string {
  if (!cleaned) return "";
  const digits = cleaned.replace(/\D/g, "");
  if (digits.length < 7 || /\p{L}/u.test(cleaned)) return cleaned;
  let digitIndex = 0;
  return Array.from(cleaned).map((ch) => {
    if (!/\d/.test(ch)) return ch;
    digitIndex += 1;
    return digitIndex <= 3 || digitIndex > digits.length - 2 ? ch : "•";
  }).join("");
}

type TelephonyEventMeta = { emoji: string; label: string };

function telephonyEventMeta(eventType: string): TelephonyEventMeta {
  switch (eventType) {
    case "call_completed":
      return { emoji: "📞", label: "통화 완료 / Call Completed" };
    case "call_missed":
      return { emoji: "📞", label: "부재중 전화 / Missed Call" };
    case "call_started":
      return { emoji: "📞", label: "통화 시작 / Call Started" };
    case "sms_received":
      return { emoji: "💬", label: "SMS 수신 / SMS Received" };
    case "sms_sent":
      return { emoji: "💬", label: "SMS 발신 / SMS Sent" };
    case "rcs_received":
      return { emoji: "💬", label: "RCS 수신 / RCS Received" };
    case "voicemail":
      return { emoji: "📼", label: "음성사서함 / Voicemail" };
    case "telephony_event":
      return { emoji: "🔔", label: "전화 이벤트 / Telephony Event" };
    default:
      return { emoji: "🔔", label: `전화 이벤트 / Telephony Event (${eventType})` };
  }
}

function formatTelephonySummary(params: {
  eventType: string;
  direction: "inbound" | "outbound" | null;
  counterparty: string;
  durationSec: number | null;
  summaryText: string;
}): string {
  const meta = telephonyEventMeta(params.eventType);
  const lines = [`${meta.emoji} 전화/문자 알림 · ${meta.label}`];
  if (params.direction) {
    lines.push(`- 방향 / Direction: ${params.direction === "inbound" ? "수신 / Inbound" : "발신 / Outbound"}`);
  }
  if (params.counterparty) {
    lines.push(`- 상대방 / Counterparty: ${params.counterparty}`);
  }
  if (params.durationSec !== null) {
    const rounded = Math.round(params.durationSec * 10) / 10;
    lines.push(`- 통화 시간 / Duration: ${rounded}초 / ${rounded}s`);
  }
  if (params.summaryText) {
    lines.push("", params.summaryText);
  }
  return lines.join("\n").trim();
}

function resolveTelephonySender(
  body: Record<string, unknown>,
  defaultPeerId = (process.env.PEERS_TELEPHONY_PEER_ID ?? "").trim(),
): PeerWithAlias | null {
  const candidates = [body.peer_id, body.peer, body.from_id, defaultPeerId];
  for (const candidate of candidates) {
    if (typeof candidate !== "string" || !candidate.trim()) continue;
    const raw = candidate.trim();
    const direct = resolvePeer(raw);
    if (direct && (direct.role ?? "").trim().toLowerCase() !== "human") return direct;
    try {
      const resolved = resolveRecipient(raw);
      if (resolved && (resolved.role ?? "").trim().toLowerCase() !== "human") return resolved;
    } catch {
      // Telephony attribution is best-effort only; an unknown peer or host
      // without a representative child must never reject the human alert.
    }
  }
  return null;
}

function deliverTelephonyHumanSummary(params: {
  senderId: string;
  senderAlias: string;
  senderIsPeer: boolean;
  humanTarget: PeerWithAlias;
  roomId: string;
  formattedSummary: string;
}): number {
  const messageId = insertMessageRow(
    params.senderId,
    params.humanTarget.id,
    params.formattedSummary,
    params.senderAlias,
    params.senderIsPeer ? "peer" : "system",
    [],
    params.roomId,
    null,
  );

  const senderNotifyMode: NotifyMode = getPeerNotifyMode
    ? getPeerNotifyMode(params.senderId)
    : (isPeerNotifyMuted(params.senderId) ? "off" : "all");
  let dispatchedAlert: { message_id: number; room_id: string | null } | null = null;
  if (!params.roomId.startsWith("peer:") && canDispatchNotify(senderNotifyMode, "message", {
    proactive: true,
    fromKind: params.senderIsPeer ? "peer" : "system",
  })) {
    const preview = clipTelephonyText(params.formattedSummary.trim(), 140) || "새 전화/문자 알림";
    const pushPayload = {
      title: params.senderAlias,
      body: preview,
      url: `/dashboard#room=${encodeURIComponent(params.roomId)}`,
      room_id: params.roomId,
      message_id: String(messageId),
      tag: `room-${params.roomId}`,
      kind: "message",
      type: "message" as const,
    };
    if (dispatchPushToAll) {
      void dispatchPushToAll(pushPayload);
    } else {
      void sendWebPushToAll(pushPayload);
    }
    dispatchedAlert = dispatchAlertMessage
      ? dispatchAlertMessage({ messageId, roomId: params.roomId, kind: "telephony", emitForeground: false })
      : null;
    if (!dispatchAlertMessage && alertSubscribers.size) {
      const row = selectMessageById.get(messageId) as MessageRow | null;
      if (row) {
        const alertMsg = event("message", toMessage(row));
        for (const controller of alertSubscribers) push(controller, alertMsg);
      }
    }
  }
  notifyMessage(params.humanTarget.id, messageId);
  if (dispatchedAlert && emitForegroundAlertEvent) {
    emitForegroundAlertEvent(dispatchedAlert.message_id, dispatchedAlert.room_id);
  }
  return messageId;
}

async function handleTelephonyTest(req: Request): Promise<Response> {
  if (!(await hasTelephonyManagementAuth(req))) {
    return telephonyJsonResponse({ error: "unauthorized" }, { status: 401 });
  }
  const rawBody = await req.text();
  let body: unknown = {};
  if (rawBody.trim()) {
    try {
      body = JSON.parse(rawBody);
    } catch {
      return telephonyJsonResponse({ ok: false, error: "invalid_json" }, { status: 400 });
    }
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    throw new RequestValidationError("Expected a JSON object");
  }
  const payload = body as Record<string, unknown>;
  if ("dry_run" in payload && typeof payload.dry_run !== "boolean") {
    throw new RequestValidationError("dry_run must be a boolean");
  }
  if ("peer_id" in payload && payload.peer_id !== null && typeof payload.peer_id !== "string") {
    throw new RequestValidationError("peer_id must be a string");
  }
  if ("summary" in payload && payload.summary !== null && typeof payload.summary !== "string") {
    throw new RequestValidationError("summary must be a string");
  }

  const effective = getEffectiveTelephonyConfig();
  const dryRun = payload.dry_run === true;
  const explicitPeerId = typeof payload.peer_id === "string" ? sanitizeTelephonySingleLine(payload.peer_id, 64) : "";
  const peerRef = explicitPeerId || effective.default_peer_id;
  const summary = (typeof payload.summary === "string" ? sanitizeTelephonyMultiline(payload.summary, 3000) : "") ||
    TELEPHONY_TEST_DEFAULT_SUMMARY;
  const senderPeer = resolveTelephonySender({ peer_id: peerRef }, "");
  const senderId = senderPeer?.id ?? "dashboard";
  const senderAlias = senderPeer ? (senderPeer.alias ?? senderPeer.id) : "Dashboard";
  const humanTarget = resolvePrimaryHumanRecipient();
  const roomId = senderId !== "dashboard" ? `direct:${senderId}` : "all";

  let messageId: number | null = null;
  if (!dryRun) {
    const nowMs = Date.now();
    pruneTelephonyDeliveryWindow(nowMs);
    if (telephonyDeliveryTimestamps.length >= effective.max_per_hour) {
      return telephonyJsonResponse({ ok: false, error: "rate_limit_exceeded" }, { status: 429 });
    }
    telephonyDeliveryTimestamps.push(nowMs);
    messageId = deliverTelephonyHumanSummary({
      senderId,
      senderAlias,
      senderIsPeer: Boolean(senderPeer),
      humanTarget,
      roomId,
      formattedSummary: summary,
    });
  }

  return telephonyJsonResponse({
    ok: true,
    dry_run: dryRun,
    ...(messageId === null ? {} : { message_id: messageId }),
    room_id: roomId,
    target_id: humanTarget.id,
    summary,
  });
}

async function handleTelephonyWebhook(req: Request): Promise<Response> {
  const effective = getEffectiveTelephonyConfig();
  const webhookSecret = effective.webhook_secret;
  const bearerToken = bearerTokenFromRequest(req);
  const hubTokenValid = HUB_TOKEN.length > 0 && validToken(bearerToken);
  const webhookSecretValid = webhookSecret.length > 0 && hasValidTelephonyWebhookSecret(req, webhookSecret);
  if (!hubTokenValid && !webhookSecretValid) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  if (effective.hasStoredRow && !effective.enabled) {
    return Response.json(
      { ok: false, error: "telephony_disabled", message: "Telephony integration is disabled in hub settings" },
      { status: 403 },
    );
  }
  let body: unknown;
  try {
    const rawWebhookBody = await req.text();
    if (utf8Bytes(rawWebhookBody) > 256 * 1024) {
      return Response.json({ ok: false, error: "payload_too_large" }, { status: 413 });
    }
    body = rawWebhookBody.trim() ? JSON.parse(rawWebhookBody) : {};
  } catch {
    return Response.json({ ok: false, error: "invalid_json" }, { status: 400 });
  }
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return Response.json({ ok: false, error: "invalid_request", message: "Expected a JSON object" }, { status: 400 });
  }
  const payload = body as Record<string, unknown>;

  const rawEventType = firstTelephonyString(payload, ["event_type", "type"], 48);
  const eventType = rawEventType.toLowerCase().replace(/[^a-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "") || "telephony_event";

  const rawDirection = firstTelephonyString(payload, ["direction"], 16).toLowerCase();
  let direction: "inbound" | "outbound" | null = null;
  if (rawDirection) {
    if (rawDirection !== "inbound" && rawDirection !== "outbound") {
      return Response.json({ ok: false, error: "invalid_request", message: "direction must be inbound or outbound" }, { status: 400 });
    }
    direction = rawDirection;
  }

  const rawCounterparty = firstTelephonyString(payload, ["phone", "counterparty", "from_number", "to_number"], 64);
  if (effective.allowed_numbers.length > 0) {
    const normalizedCounterparty = normalizeTelephonyMatchKey(rawCounterparty);
    const allowedKeys = new Set(
      effective.allowed_numbers
        .map((entry) => normalizeTelephonyMatchKey(entry))
        .filter((entry) => entry.length > 0),
    );
    if (!normalizedCounterparty || !allowedKeys.has(normalizedCounterparty)) {
      return Response.json(
        { ok: false, error: "number_not_allowed", message: "Counterparty number is not in allowed_numbers" },
        { status: 403 },
      );
    }
  }
  const counterparty = maskTelephonyCounterparty(rawCounterparty);
  const summaryText = firstTelephonyString(payload, ["summary", "text", "body", "transcript_summary"], 3000, true);
  if (!summaryText && !counterparty) {
    return Response.json(
      { ok: false, error: "invalid_request", message: "summary/text/body/transcript_summary is required when no counterparty is provided" },
      { status: 400 },
    );
  }

  let durationSec: number | null = null;
  if (payload.duration_sec !== undefined && payload.duration_sec !== null && payload.duration_sec !== "") {
    const parsedDuration = typeof payload.duration_sec === "number" ? payload.duration_sec : Number(payload.duration_sec);
    if (!Number.isFinite(parsedDuration) || parsedDuration < 0) {
      return Response.json(
        { ok: false, error: "invalid_request", message: "duration_sec must be a finite non-negative number" },
        { status: 400 },
      );
    }
    durationSec = parsedDuration;
  }

  const senderPeer = resolveTelephonySender(payload, effective.default_peer_id);
  const senderId = senderPeer?.id ?? "dashboard";
  const senderAlias = senderPeer ? (senderPeer.alias ?? senderPeer.id) : "Dashboard";
  const humanTarget = resolvePrimaryHumanRecipient();
  let explicitRoomId: string | null = null;
  try {
    explicitRoomId = normalizeRoomId(payload.room_id);
  } catch (err) {
    const msg = err instanceof RequestValidationError ? err.message : "Invalid room_id";
    return Response.json({ ok: false, error: "invalid_request", message: msg }, { status: 400 });
  }
  const roomId = explicitRoomId ?? (senderId !== "dashboard" ? `direct:${senderId}` : "all");
  const formattedSummary = formatTelephonySummary({
    eventType,
    direction,
    counterparty,
    durationSec,
    summaryText,
  });

  if (payload.dry_run === true) {
    return Response.json({
      ok: true,
      dry_run: true,
      summary: formattedSummary,
      target_id: humanTarget.id,
      room_id: roomId,
    });
  }

  const explicitProviderEventId = firstTelephonyString(payload, ["event_id", "provider_event_id"], 160);
  const externalCallId = firstTelephonyString(payload, ["external_call_id", "call_id"], 160);
  const captureCallKey = externalCallId || explicitProviderEventId;
  const deliveryKey = effective.save_call_transcripts === true && explicitProviderEventId
    ? `${eventType}:${explicitProviderEventId}`
    : null;
  const priorDelivery = deliveryKey
    ? db.query("SELECT message_id FROM telephony_delivery_dedup WHERE delivery_key = ?").get(deliveryKey) as { message_id: number | null } | null
    : null;
  let messageId: number;
  if (priorDelivery) {
    messageId = Number(priorDelivery.message_id ?? 0);
  } else {
    const nowMs = Date.now();
    pruneTelephonyDeliveryWindow(nowMs);
    if (telephonyDeliveryTimestamps.length >= effective.max_per_hour) {
      return Response.json({ ok: false, error: "rate_limit_exceeded" }, { status: 429 });
    }
    telephonyDeliveryTimestamps.push(nowMs);

    messageId = deliverTelephonyHumanSummary({
      senderId,
      senderAlias,
      senderIsPeer: Boolean(senderPeer),
      humanTarget,
      roomId,
      formattedSummary,
    });
    if (deliveryKey) {
      db.run(
        "INSERT OR IGNORE INTO telephony_delivery_dedup (delivery_key, message_id, created_at) VALUES (?, ?, ?)",
        [deliveryKey, messageId, new Date().toISOString()],
      );
    }
  }

  // Transcript capture is deliberately independent of the user-facing delivery:
  // a capture retry never redelivers the summary, and a capture failure never
  // changes the legacy webhook response. Structured segments win over plain text.
  if (effective.save_call_transcripts === true && eventType === "call_completed" && captureCallKey && roomId !== "all") {
    try {
      const structured = Array.isArray(payload.segments) ? payload.segments : null;
      const plainTranscript = typeof payload.transcript === "string" ? payload.transcript.trim() : "";
      const segments = structured
        ? structured.map((item, index) => {
            const raw = item && typeof item === "object" && !Array.isArray(item) ? item as Record<string, unknown> : {};
            return {
              seq: index + 1,
              speaker: typeof raw.speaker === "string" && raw.speaker.trim() ? raw.speaker.trim() : "human",
              role: typeof raw.role === "string" && raw.role.trim() ? raw.role.trim() : (typeof raw.speaker === "string" ? raw.speaker.trim() : "human"),
              text: typeof raw.text === "string" ? raw.text : "",
              start_ms: raw.start_ms ?? raw.startMs ?? null,
              end_ms: raw.end_ms ?? raw.endMs ?? null,
              provenance: raw.provenance === "relay_summary" ? "relay_summary" : "verbatim",
            };
          }).filter((segment) => segment.text.trim())
        : (plainTranscript ? [{ seq: 1, speaker: "human", role: "human", text: plainTranscript }] : []);
      if (segments.length) {
        const endedAt = new Date().toISOString();
        const startedAt = durationSec !== null ? new Date(Date.parse(endedAt) - Math.round(durationSec * 1000)).toISOString() : endedAt;
        saveVoiceTranscriptPayload({
          call_key: captureCallKey,
          room_id: roomId,
          source: "telephony",
          provenance: structured ? "verbatim" : "transcribe_plain",
          timing_mode: structured ? "measured" : "unavailable",
          started_at: startedAt,
          ended_at: endedAt,
          summary: "통화 완료",
          segments,
        }, voiceOwnerScope("telephony", roomId, humanTarget.id));
      }
    } catch {
      // Optional capture must not alter webhook delivery semantics.
    }
  }

  return Response.json({
    ok: true,
    dry_run: false,
    message_id: messageId,
    room_id: roomId,
    target_id: humanTarget.id,
    summary: formattedSummary,
  });
}


  return {
    hasValidTelephonyWebhookSecret,
    handleGetTelephonyConfig,
    handlePutTelephonyConfig,
    handleDeleteTelephonyConfig,
    handleRevealTelephonyConfig,
    handleTelephonyTest,
    handleTelephonyWebhook,
  };
}
