// Voice / STT / TTS / Realtime / Voice Transcript subsystem, extracted
// verbatim from broker.remote-hub.ts (Broker Phase 1B). Runtime dependencies —
// the SQLite handle, broker.remote-hub.ts helpers, and the broker-local error
// constructors (RequestConflictError / RequestVolumeError / PeerNotFoundError,
// injected so broker-side `instanceof` handling stays intact) — are injected
// via VoiceDeps so this module never imports the broker directly.

import { createHash, createHmac, randomBytes } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import type { Database } from "bun:sqlite";

import { RequestValidationError } from "./link_preview";
import { createTinyAsr } from "./tinyasr";
import { scrubVaultEnv } from "./vault";
import { deriveHubBotMode, loadHubBotConfig, type HubBotSettingStore } from "../hubbot_auth";
import { HUBBOT_ID, HUBBOT_NAME } from "../hubbot_shared.ts";

// Structural subsets of broker.remote-hub.ts shapes used by this module.
// (TaskPriority shadows the broker union locally; PeerWithAlias is the peer
// target shape consumed by the LiveKit call-token minting path.)
type TaskPriority = "low" | "normal" | "high";
type PeerWithAlias = {
  id: string;
  alias: string | null;
  alias_custom?: number | boolean;
  host_id: string | null;
  agent_id: string | null;
};

export interface VoiceDeps {
  db: Database;
  /** Folder the hub database is in; local speech models are kept beside it. */
  dataDir: string;
  hubBotSettingStore: HubBotSettingStore;
  touchHubBotVoiceCallTtl: () => void;
  verifyCloudflareAccess: (req: Request) => Promise<string | null>;
  isHubBotTargetAddress: (toId: unknown, roomId?: string | null) => boolean;
  getPeer: (id: string) => PeerWithAlias | null;
  resolvePeer: (address: string) => PeerWithAlias | null;
  resolveRecipient: (address: string) => PeerWithAlias | null;
  resolvePrimaryHumanRecipient: () => PeerWithAlias;
  resolveBotScheduleBot: (raw: unknown) => PeerWithAlias;
  handleCreateTask: (
    body: Record<string, unknown>,
    defaultCreator?: string,
    opts?: { deferNotifications?: boolean },
  ) => { task: { id: number }; flushNotifications?: () => void };
  getTaskById: (id: number) => any;
  toTaskPublic: (row: any) => unknown;
  normalizeTaskPriority: (raw: unknown, fallback?: TaskPriority) => TaskPriority;
  normalizeTaskAssignees: (raw: unknown) => string[];
  parseRoomMembersJson: (raw: string) => string[];
  objectThreadKey: (kind: "task" | "schedule" | "approval", id: number) => string;
  normalizeCanonicalInstant: (value: unknown, field: string) => string;
  insertActivityEvent: (input: {
    kind: string;
    objectKey: string;
    roomId?: string | null;
    actorId?: string | null;
    revision?: number | null;
    summary: string;
    payload?: Record<string, unknown>;
  }) => number;
  broadcastSnapshot: () => void;
  RequestConflictError: new (message: string) => Error;
  RequestVolumeError: new (message: string, statusCode?: number, closeConnection?: boolean) => Error;
  PeerNotFoundError: new (message: string) => Error;
}

export function utf8Bytes(value: string): number {
  return Buffer.byteLength(value, "utf8");
}

export function createVoiceModule(deps: VoiceDeps) {
  const {
    db,
    dataDir,
    hubBotSettingStore,
    touchHubBotVoiceCallTtl,
    verifyCloudflareAccess,
    isHubBotTargetAddress,
    getPeer,
    resolvePeer,
    resolveRecipient,
    resolvePrimaryHumanRecipient,
    resolveBotScheduleBot,
    handleCreateTask,
    getTaskById,
    toTaskPublic,
    normalizeTaskPriority,
    normalizeTaskAssignees,
    parseRoomMembersJson,
    objectThreadKey,
    normalizeCanonicalInstant,
    insertActivityEvent,
    broadcastSnapshot,
    RequestConflictError,
    RequestVolumeError,
    PeerNotFoundError,
  } = deps;

const tinyAsr = createTinyAsr({ dataDir });

// Voice STT configuration: Direct API (Deepgram Nova-3 / ElevenLabs Scribe / OpenAI / Groq / Cohere Transcribe 2, zero worker),
// TinyASR on this computer (broker/tinyasr.ts, no key)
// + optional LiveKit WebRTC real-time calls (persisted in hub_settings or env).
type DirectSttProvider = "deepgram" | "elevenlabs" | "openai" | "groq" | "cohere" | "tinyasr";
type VoiceSttProvider = DirectSttProvider | "livekit" | "device" | "none";
type CloudTtsProvider = "openai" | "elevenlabs" | "google" | "deepgram";
type VoiceTtsProvider = CloudTtsProvider | "device";
type VoiceCallMode = "pipeline" | "realtime";
type VoiceCallTaskMode = "off" | "auto_create" | "proposal_review";

interface VoiceSttConfig {
  provider: VoiceSttProvider;
  directProvider: DirectSttProvider;
  directSttEnabled: boolean;
  directApiKey: string;
  directModel: string;
  directBaseUrl: string;
  ttsProvider: VoiceTtsProvider;
  ttsEnabled: boolean;
  ttsApiKey: string;
  ttsReusingSttKey: boolean;
  ttsModel: string;
  ttsVoice: string;
  ttsBaseUrl: string;
  livekitEnabled: boolean;
  url: string;
  apiKey: string;
  apiSecret: string;
  agentName: string;
  model: string;
  language: string;
  callMode: VoiceCallMode;
  realtimeModel: string;
  realtimeVoice: string;
  callAutoSummary: boolean;
  callAutoTask: boolean;
  saveTranscript: boolean;
  callTaskMode: VoiceCallTaskMode;
  falseInterruptionTimeout: number;
  source: "ui" | "env" | "none";
}

interface StoredVoiceConfig {
  provider?: string;
  direct_api_key?: string;
  /** Whose key direct_api_key is while a service that needs none (TinyASR, device) is in use. */
  direct_api_key_provider?: string;
  direct_model?: string;
  direct_base_url?: string;
  tts_provider?: string;
  tts_api_key?: string;
  tts_model?: string;
  tts_voice?: string;
  tts_base_url?: string;
  url?: string;
  api_key?: string;
  api_secret?: string;
  agent_name?: string;
  model?: string;
  language?: string;
  call_mode?: string;
  realtime_model?: string;
  realtime_voice?: string;
  call_auto_summary?: boolean;
  call_auto_task?: boolean;
  save_transcript?: boolean;
  call_task_mode?: string;
  false_interruption_timeout?: number;
}

const MAX_VOICE_AUDIO_BYTES = 15 * 1024 * 1024; // 15 MB

function normalizeDirectProvider(raw: unknown): DirectSttProvider | null {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (s === "deepgram" || s === "elevenlabs" || s === "openai" || s === "groq" || s === "cohere" || s === "tinyasr") return s;
  return null;
}

function normalizeCloudTtsProvider(raw: unknown): CloudTtsProvider | null {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (s === "openai" || s === "elevenlabs" || s === "google" || s === "deepgram") return s;
  return null;
}

function normalizeVoiceCallMode(raw: unknown): VoiceCallMode | null {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (s === "pipeline" || s === "realtime") return s;
  return null;
}

function normalizeVoiceCallTaskMode(raw: unknown): VoiceCallTaskMode | null {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  if (s === "off" || s === "auto_create" || s === "proposal_review") return s;
  return null;
}

function voiceBooleanConfig(raw: unknown, fallback: boolean): boolean {
  if (typeof raw === "boolean") return raw;
  if (typeof raw === "string") {
    const s = raw.trim().toLowerCase();
    if (["1", "true", "yes", "on"].includes(s)) return true;
    if (["0", "false", "no", "off"].includes(s)) return false;
  }
  return fallback;
}

function clampFalseInterruptionTimeout(raw: unknown, fallback = 1.2): number {
  const n = typeof raw === "number"
    ? raw
    : typeof raw === "string" && raw.trim()
      ? Number(raw)
      : Number.NaN;
  if (!Number.isFinite(n)) return fallback;
  return Math.min(5.0, Math.max(0.3, n));
}

function defaultTtsModel(provider: CloudTtsProvider): string {
  switch (provider) {
    case "openai":
      return "gpt-4o-mini-tts";
    case "elevenlabs":
      return "eleven_multilingual_v2";
    case "google":
      return "ko-KR-Neural2-A";
    case "deepgram":
      return "aura-2-thalia-en";
  }
}

function defaultTtsVoice(provider: CloudTtsProvider): string {
  switch (provider) {
    case "openai":
      return "coral";
    case "elevenlabs":
      return "21m00Tcm4TlvDq8ikWAM";
    case "google":
      return "ko-KR-Neural2-A";
    case "deepgram":
      return "aura-2-thalia-en";
  }
}

function defaultTtsBaseUrl(provider: CloudTtsProvider): string {
  switch (provider) {
    case "openai":
      return "https://api.openai.com";
    case "elevenlabs":
      return "https://api.elevenlabs.io";
    case "google":
      return "https://texttospeech.googleapis.com";
    case "deepgram":
      return "https://api.deepgram.com";
  }
}

function defaultDirectSttModel(provider: DirectSttProvider): string {
  switch (provider) {
    case "deepgram":
      return "nova-3";
    case "elevenlabs":
      return "scribe_v2";
    case "openai":
      return "gpt-4o-mini-transcribe";
    case "groq":
      return "whisper-large-v3-turbo";
    case "cohere":
      return "cohere-transcribe-2.0";
    case "tinyasr":
      return "tinyasr";
  }
}

function defaultDirectSttBaseUrl(provider: DirectSttProvider): string {
  switch (provider) {
    case "deepgram":
      return "https://api.deepgram.com";
    case "elevenlabs":
      return "https://api.elevenlabs.io";
    case "openai":
      return "https://api.openai.com";
    case "groq":
      return "https://api.groq.com/openai";
    case "cohere":
      return "https://api.cohere.com";
    case "tinyasr":
      return "";
  }
}

const VOICE_SETTINGS_KEY = "voice_livekit_config";
let voiceWorkerLastSeenMs = 0;
let voiceWorkerAgentName = "";

function isVoiceWorkerOnline(expectedAgent?: string): boolean {
  if (voiceWorkerLastSeenMs <= 0) return false;
  if (Date.now() - voiceWorkerLastSeenMs > 90_000) return false;
  const exp = (expectedAgent ?? "").trim();
  if (exp && voiceWorkerAgentName && voiceWorkerAgentName !== exp) return false;
  return true;
}

function recordVoiceWorkerHeartbeat(body: Record<string, unknown>) {
  voiceWorkerLastSeenMs = Date.now();
  const name = typeof body.agent_name === "string" ? body.agent_name.trim() : "";
  if (name) voiceWorkerAgentName = name;
  return Response.json({
    ok: true,
    worker_online: true,
    agent_name: voiceWorkerAgentName || getVoiceSttConfig().agentName,
    last_seen: new Date(voiceWorkerLastSeenMs).toISOString(),
  });
}

function readStoredVoiceConfig(): StoredVoiceConfig {
  try {
    const row = db.query("SELECT value FROM hub_settings WHERE key = ?").get(VOICE_SETTINGS_KEY) as { value: string } | null;
    if (!row?.value) return {};
    const parsed = JSON.parse(row.value);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed as StoredVoiceConfig : {};
  } catch {
    return {};
  }
}

function maskKeyHint(raw: string): string {
  const s = raw.trim();
  if (!s) return "";
  if (s.length <= 6) return `${s.slice(0, 2)}…`;
  return `${s.slice(0, 4)}…${s.slice(-3)}`;
}

/**
 * TinyASR needs no key, so the cloud key saved before it stays usable for
 * speech playback, calls, and switching back.
 */
function keptDirectKey(provider: string, stored: StoredVoiceConfig = readStoredVoiceConfig()): string {
  return normalizeDirectProvider(stored.provider) === "tinyasr" && stored.direct_api_key_provider === provider
    ? (stored.direct_api_key ?? "").trim()
    : "";
}

function getVoiceSttConfig(): VoiceSttConfig {
  const stored = readStoredVoiceConfig();
  const envUrl = (process.env.LIVEKIT_URL ?? "").trim().replace(/\/+$/, "");
  const envKey = (process.env.LIVEKIT_API_KEY ?? "").trim();
  const envSecret = (process.env.LIVEKIT_API_SECRET ?? "").trim();

  const uiUrl = (stored.url ?? "").trim().replace(/\/+$/, "");
  const uiKey = (stored.api_key ?? "").trim();
  const uiSecret = (stored.api_secret ?? "").trim();

  const url = uiUrl || envUrl;
  const apiKey = uiKey || envKey;
  const apiSecret = uiSecret || envSecret;
  const agentName = (stored.agent_name ?? process.env.LIVEKIT_STT_AGENT_NAME ?? "peers-stt").trim() || "peers-stt";
  const model = (stored.model ?? process.env.LIVEKIT_STT_MODEL ?? "deepgram/nova-3").trim() || "deepgram/nova-3";
  const language = (stored.language ?? process.env.PEERS_STT_LANGUAGE ?? process.env.LIVEKIT_STT_LANGUAGE ?? "ko").trim() || "ko";
  const livekitEnabled = Boolean(url && apiKey && apiSecret);

  const envDeepgramKey = (process.env.DEEPGRAM_API_KEY ?? "").trim();
  const envElevenLabsKey = (process.env.ELEVENLABS_API_KEY ?? process.env.ELEVEN_API_KEY ?? "").trim();
  const envOpenAiKey = (process.env.OPENAI_STT_API_KEY ?? "").trim();
  const envGroqKey = (process.env.GROQ_STT_API_KEY ?? "").trim();
  const envCohereKey = (process.env.COHERE_STT_API_KEY ?? "").trim();
  const envDirectProvider = normalizeDirectProvider(process.env.PEERS_STT_PROVIDER);
  const storedDirectProvider = normalizeDirectProvider(stored.provider);

  const directProvider: DirectSttProvider =
    storedDirectProvider
    ?? envDirectProvider
    ?? (envDeepgramKey ? "deepgram" : envElevenLabsKey ? "elevenlabs" : envGroqKey ? "groq" : envOpenAiKey ? "openai" : envCohereKey ? "cohere" : "deepgram");

  const envKeyForProvider = directProvider === "deepgram"
    ? envDeepgramKey
    : directProvider === "elevenlabs"
      ? envElevenLabsKey
      : directProvider === "groq"
        ? (envGroqKey || (envDirectProvider === "groq" ? (process.env.GROQ_API_KEY ?? "").trim() : ""))
        : directProvider === "cohere"
          ? (envCohereKey || (envDirectProvider === "cohere" ? (process.env.COHERE_API_KEY ?? "").trim() : ""))
          : (envOpenAiKey || (envDirectProvider === "openai" ? (process.env.OPENAI_API_KEY ?? "").trim() : ""));

  const uiDirectKey = (stored.direct_api_key ?? "").trim();
  const uiTtsKeyShared = (stored.tts_api_key ?? "").trim();
  const storedTtsProviderNorm = normalizeCloudTtsProvider(stored.tts_provider);
  const sharedTtsKeyForDirect = (
    !uiDirectKey
    && uiTtsKeyShared
    && (
      (directProvider === "elevenlabs" && storedTtsProviderNorm === "elevenlabs")
      || (directProvider === "openai" && storedTtsProviderNorm === "openai")
      || (directProvider === "deepgram" && storedTtsProviderNorm === "deepgram")
    )
  ) ? uiTtsKeyShared : "";
  const directApiKey = directProvider === "tinyasr" ? "" : uiDirectKey || sharedTtsKeyForDirect || envKeyForProvider;
  const directModel = directProvider === "tinyasr" ? defaultDirectSttModel(directProvider) : (
    stored.direct_model
    ?? process.env.PEERS_STT_MODEL
    ?? defaultDirectSttModel(directProvider)
  ).trim() || defaultDirectSttModel(directProvider);
  const directBaseUrl = (
    stored.direct_base_url
    ?? process.env.PEERS_STT_BASE_URL
    ?? ""
  ).trim().replace(/\/+$/, "");

  const storedProviderRaw = (stored.provider ?? "").trim().toLowerCase();
  const directSttEnabled = directProvider === "tinyasr"
    ? tinyAsr.status(language).state === "ready"
    : Boolean(directApiKey);
  // Device STT (Web Speech API on Web, platform speech on Mobile) is the keyless
  // default: it wins whenever no cloud STT key or LiveKit setup exists, or the
  // user explicitly picked "device" in the voice settings dialog.
  let provider: VoiceSttProvider = "device";
  if (storedProviderRaw === "device") {
    provider = "device";
  } else if (storedProviderRaw === "livekit" && livekitEnabled) {
    provider = "livekit";
  } else if (storedDirectProvider && directSttEnabled) {
    provider = storedDirectProvider;
  } else if (directSttEnabled) {
    provider = directProvider;
  } else if (livekitEnabled) {
    provider = "livekit";
  }

  const storedTtsProviderRaw = (stored.tts_provider ?? "").trim().toLowerCase();
  const envTtsProvider = normalizeCloudTtsProvider(process.env.PEERS_TTS_PROVIDER);
  const storedTtsCloud = normalizeCloudTtsProvider(stored.tts_provider);
  const resolvedTtsProvider: VoiceTtsProvider = storedTtsProviderRaw === "device"
    ? "device"
    : (storedTtsCloud ?? envTtsProvider ?? "device");

  let ttsApiKey = "";
  let ttsReusingSttKey = false;
  let ttsModel = "";
  let ttsVoice = "";
  let ttsBaseUrl = "";

  if (resolvedTtsProvider !== "device") {
    const uiTtsKey = (stored.tts_api_key ?? "").trim();
    const envTtsKey = resolvedTtsProvider === "openai"
      ? ((process.env.OPENAI_TTS_API_KEY ?? "").trim() || (envTtsProvider === "openai" ? (process.env.OPENAI_API_KEY ?? "").trim() : ""))
      : resolvedTtsProvider === "elevenlabs"
        ? (process.env.ELEVENLABS_API_KEY ?? process.env.ELEVEN_API_KEY ?? "").trim()
        : resolvedTtsProvider === "google"
          ? (process.env.GOOGLE_TTS_API_KEY ?? "").trim()
          : (process.env.DEEPGRAM_API_KEY ?? "").trim();
    if (uiTtsKey) {
      ttsApiKey = uiTtsKey;
    } else if (
      (resolvedTtsProvider === "openai" && directProvider === "openai" && directApiKey)
      || (resolvedTtsProvider === "elevenlabs" && directProvider === "elevenlabs" && directApiKey)
      || (resolvedTtsProvider === "deepgram" && directProvider === "deepgram" && directApiKey)
    ) {
      ttsApiKey = directApiKey;
      ttsReusingSttKey = true;
    } else if (keptDirectKey(resolvedTtsProvider, stored)) {
      ttsApiKey = keptDirectKey(resolvedTtsProvider, stored);
      ttsReusingSttKey = true;
    } else {
      ttsApiKey = envTtsKey;
    }
    ttsModel = (stored.tts_model ?? process.env.PEERS_TTS_MODEL ?? defaultTtsModel(resolvedTtsProvider)).trim()
      || defaultTtsModel(resolvedTtsProvider);
    ttsVoice = (stored.tts_voice ?? process.env.PEERS_TTS_VOICE ?? defaultTtsVoice(resolvedTtsProvider)).trim()
      || defaultTtsVoice(resolvedTtsProvider);
    ttsBaseUrl = (stored.tts_base_url ?? process.env.PEERS_TTS_BASE_URL ?? "").trim().replace(/\/+$/, "");
  }
  const ttsEnabled = resolvedTtsProvider !== "device" && Boolean(ttsApiKey);

  const callMode = normalizeVoiceCallMode(stored.call_mode)
    ?? normalizeVoiceCallMode(process.env.PEERS_CALL_MODE)
    ?? "pipeline";
  const realtimeModel = (
    stored.realtime_model
    ?? process.env.PEERS_REALTIME_MODEL
    ?? "openai/gpt-realtime-2.1"
  ).trim() || "openai/gpt-realtime-2.1";
  const realtimeVoice = (
    stored.realtime_voice
    ?? process.env.PEERS_REALTIME_VOICE
    ?? "coral"
  ).trim() || "coral";
  const callAutoSummary = voiceBooleanConfig(
    stored.call_auto_summary ?? process.env.PEERS_CALL_AUTO_SUMMARY,
    true,
  );
  const callAutoTask = voiceBooleanConfig(
    stored.call_auto_task ?? process.env.PEERS_CALL_AUTO_TASK,
    false,
  );
  const saveTranscript = voiceBooleanConfig(
    stored.save_transcript ?? process.env.PEERS_CALL_SAVE_TRANSCRIPT,
    false,
  );
  const explicitTaskMode = normalizeVoiceCallTaskMode(stored.call_task_mode ?? process.env.PEERS_CALL_TASK_MODE);
  let callTaskMode: VoiceCallTaskMode = explicitTaskMode ?? (callAutoTask ? "auto_create" : "off");
  if (callTaskMode === "proposal_review" && !saveTranscript) callTaskMode = "off";
  const falseInterruptionTimeout = clampFalseInterruptionTimeout(
    stored.false_interruption_timeout ?? process.env.PEERS_CALL_FALSE_INTERRUPTION_TIMEOUT_SEC,
  );

  const hasUiSecret = Boolean(uiDirectKey || (stored.tts_api_key ?? "").trim() || uiUrl || uiKey || uiSecret);
  const source: "ui" | "env" | "none" = ((provider === "none" || provider === "device") && !ttsEnabled)
    ? "none"
    : hasUiSecret ? "ui" : "env";

  return {
    provider,
    directProvider,
    directSttEnabled,
    directApiKey,
    directModel,
    directBaseUrl,
    ttsProvider: resolvedTtsProvider,
    ttsEnabled,
    ttsApiKey,
    ttsReusingSttKey,
    ttsModel,
    ttsVoice,
    ttsBaseUrl,
    livekitEnabled,
    url,
    apiKey,
    apiSecret,
    agentName,
    model,
    language,
    callMode,
    realtimeModel,
    realtimeVoice,
    callAutoSummary,
    callAutoTask,
    saveTranscript,
    callTaskMode,
    falseInterruptionTimeout,
    source,
  };
}

function publicVoiceSttConfig() {
  const cfg = getVoiceSttConfig();
  const workerOnline = isVoiceWorkerOnline(cfg.agentName);
  return {
    provider: cfg.provider,
    stt_default_engine: cfg.provider === "none" ? "device" : cfg.provider,
    tts_default_provider: cfg.ttsProvider,
    livekit_enabled: cfg.livekitEnabled,
    call_enabled: cfg.livekitEnabled,
    direct_stt_enabled: cfg.directSttEnabled,
    direct_provider: cfg.directProvider,
    direct_api_key_set: Boolean(cfg.directApiKey),
    direct_api_key_hint: maskKeyHint(cfg.directApiKey),
    direct_model: cfg.directModel,
    direct_base_url: cfg.directBaseUrl,
    // Lets an app offer TinyASR only on hubs that know it, and show its download.
    tinyasr: tinyAsr.status(cfg.language),
    tts_provider: cfg.ttsProvider,
    tts_enabled: cfg.ttsEnabled,
    tts_api_key_set: Boolean(cfg.ttsApiKey),
    tts_api_key_hint: maskKeyHint(cfg.ttsApiKey),
    tts_reusing_stt_key: cfg.ttsReusingSttKey,
    tts_model: cfg.ttsModel,
    tts_voice: cfg.ttsVoice,
    tts_base_url: cfg.ttsBaseUrl,
    livekit_enabled: cfg.livekitEnabled,
    url: cfg.url,
    model: cfg.model,
    language: cfg.language,
    call_mode: cfg.callMode,
    realtime_model: cfg.realtimeModel,
    realtime_voice: cfg.realtimeVoice,
    call_auto_summary: cfg.callAutoSummary,
    call_auto_task: cfg.callAutoTask,
    save_transcript: cfg.saveTranscript,
    call_task_mode: cfg.callTaskMode,
    false_interruption_timeout: cfg.falseInterruptionTimeout,
    agent_name: cfg.agentName,
    api_key_set: Boolean(cfg.apiKey),
    api_secret_set: Boolean(cfg.apiSecret),
    api_key_hint: maskKeyHint(cfg.apiKey),
    source: cfg.source,
    worker_online: workerOnline,
    worker_last_seen: voiceWorkerLastSeenMs > 0 ? new Date(voiceWorkerLastSeenMs).toISOString() : null,
  };
}

function resolveElevenLabsApiKey(cfg?: VoiceSttConfig): string {
  const c = cfg ?? getVoiceSttConfig();
  if (c.directProvider === "elevenlabs" && c.directApiKey) return c.directApiKey;
  if (c.ttsProvider === "elevenlabs" && c.ttsApiKey) return c.ttsApiKey;
  const stored = readStoredVoiceConfig();
  const kept = keptDirectKey("elevenlabs", stored);
  if (kept) return kept;
  if ((stored.tts_provider ?? "").trim().toLowerCase() === "elevenlabs" && (stored.tts_api_key ?? "").trim()) {
    return (stored.tts_api_key ?? "").trim();
  }
  return (process.env.ELEVEN_API_KEY ?? process.env.ELEVENLABS_API_KEY ?? "").trim();
}

function syncVoiceEnvFile(cfg: VoiceSttConfig): void {
  const envFile = (process.env.CLAUDE_PEERS_VOICE_ENV_FILE ?? "").trim();
  if (!envFile) return;
  try {
    mkdirSync(dirname(envFile), { recursive: true });
    const safe = (v: string) => v.replace(/[\r\n]+/g, "").trim();
    const elevenKey = resolveElevenLabsApiKey(cfg);
    const lines = [
      `LIVEKIT_URL=${safe(cfg.url)}`,
      `LIVEKIT_API_KEY=${safe(cfg.apiKey)}`,
      `LIVEKIT_API_SECRET=${safe(cfg.apiSecret)}`,
      `LIVEKIT_STT_AGENT_NAME=${safe(cfg.agentName)}`,
      `LIVEKIT_STT_MODEL=${safe(cfg.model)}`,
      `LIVEKIT_STT_LANGUAGE=${safe(cfg.language)}`,
      `PEERS_CALL_MODE=${safe(cfg.callMode)}`,
      `PEERS_REALTIME_MODEL=${safe(cfg.realtimeModel)}`,
      `PEERS_REALTIME_VOICE=${safe(cfg.realtimeVoice)}`,
      `PEERS_CALL_AUTO_SUMMARY=${cfg.callAutoSummary ? "1" : "0"}`,
      `PEERS_CALL_AUTO_TASK=${cfg.callAutoTask ? "1" : "0"}`,
      `PEERS_CALL_SAVE_TRANSCRIPT=${cfg.saveTranscript ? "1" : "0"}`,
      `PEERS_CALL_TASK_MODE=${safe(cfg.callTaskMode)}`,
      `PEERS_CALL_FALSE_INTERRUPTION_TIMEOUT_SEC=${cfg.falseInterruptionTimeout}`,
      ...(elevenKey ? [`ELEVEN_API_KEY=${safe(elevenKey)}`, `ELEVENLABS_API_KEY=${safe(elevenKey)}`] : []),
      "",
    ].join("\n");
    writeFileSync(envFile, lines, { encoding: "utf-8", mode: 0o600 });
    try { chmodSync(envFile, 0o600); } catch {}
  } catch (err) {
    console.error(`[voice] failed to sync env file ${envFile}:`, err);
  }
}

function saveVoiceSttConfig(body: Record<string, unknown>) {
  const prev = readStoredVoiceConfig();
  const next: StoredVoiceConfig = { ...prev };

  if (typeof body.provider === "string") {
    const p = body.provider.trim().toLowerCase();
    if (p && p !== "device" && p !== "deepgram" && p !== "elevenlabs" && p !== "openai" && p !== "groq" && p !== "cohere" && p !== "tinyasr" && p !== "livekit") {
      throw new RequestValidationError("지원하지 않는 음성 STT 제공자입니다 (device, deepgram, elevenlabs, openai, groq, cohere, tinyasr, livekit).");
    }
    if (p) next.provider = p;
  }
  const prevDirect = normalizeDirectProvider(prev.provider);
  const nextDirect = normalizeDirectProvider(next.provider);
  if (nextDirect === null || nextDirect === "tinyasr") {
    // Leaving a cloud service, also by way of device or LiveKit: remember whose key it is.
    if (prevDirect && prevDirect !== "tinyasr" && next.direct_api_key) next.direct_api_key_provider = prevDirect;
  } else if (next.direct_api_key_provider) {
    // Another service than the one the kept key is for: that key would only fail there.
    if (next.direct_api_key_provider !== nextDirect) delete next.direct_api_key;
    delete next.direct_api_key_provider;
  }
  if (nextDirect !== "tinyasr" && typeof body.direct_api_key === "string" && body.direct_api_key.trim()) {
    next.direct_api_key = body.direct_api_key.trim().slice(0, 512);
  }
  if (nextDirect !== "tinyasr" && typeof body.direct_model === "string" && body.direct_model.trim()) {
    next.direct_model = body.direct_model.trim().slice(0, 120);
  }
  if (typeof body.direct_base_url === "string") {
    const bu = body.direct_base_url.trim().replace(/\/+$/, "");
    if (bu && !/^https?:\/\/[^\s/$.?#].[^\s]*$/i.test(bu)) {
      throw new RequestValidationError("STT Base URL은 https:// 또는 http:// 로 시작해야 합니다.");
    }
    next.direct_base_url = bu;
  }
  if (typeof body.tts_provider === "string") {
    const tp = body.tts_provider.trim().toLowerCase();
    if (tp && tp !== "device" && tp !== "openai" && tp !== "elevenlabs" && tp !== "google" && tp !== "deepgram") {
      throw new RequestValidationError("지원하지 않는 TTS 제공자입니다 (device, openai, elevenlabs, google, deepgram).");
    }
    if (tp) next.tts_provider = tp;
  }
  if (typeof body.tts_api_key === "string" && body.tts_api_key.trim()) {
    next.tts_api_key = body.tts_api_key.trim().slice(0, 512);
  }
  if (typeof body.tts_model === "string" && body.tts_model.trim()) {
    next.tts_model = body.tts_model.trim().slice(0, 120);
  }
  if (typeof body.tts_voice === "string" && body.tts_voice.trim()) {
    next.tts_voice = body.tts_voice.trim().slice(0, 120);
  }
  if (typeof body.tts_base_url === "string") {
    const tbu = body.tts_base_url.trim().replace(/\/+$/, "");
    if (tbu && !/^https?:\/\/[^\s/$.?#].[^\s]*$/i.test(tbu)) {
      throw new RequestValidationError("TTS Base URL은 https:// 또는 http:// 로 시작해야 합니다.");
    }
    next.tts_base_url = tbu;
  }

  if (typeof body.url === "string") {
    const u = body.url.trim().replace(/\/+$/, "");
    if (u && !/^wss?:\/\/[^\s/$.?#].[^\s]*$/i.test(u)) {
      throw new RequestValidationError("LiveKit URL은 wss:// 또는 ws:// 로 시작해야 합니다.");
    }
    next.url = u;
  }
  if (typeof body.api_key === "string" && body.api_key.trim()) {
    next.api_key = body.api_key.trim().slice(0, 256);
  }
  if (typeof body.api_secret === "string" && body.api_secret.trim()) {
    next.api_secret = body.api_secret.trim().slice(0, 512);
  }
  if (typeof body.model === "string" && body.model.trim()) {
    next.model = body.model.trim().slice(0, 80);
  }
  if (typeof body.language === "string" && body.language.trim()) {
    next.language = body.language.trim().slice(0, 16);
  }
  if (nextDirect === "tinyasr") {
    const local = tinyAsr.status(next.language ?? "ko");
    if (local.state === "no_program") throw new RequestValidationError(local.detail);
    if (local.state !== "ready") void tinyAsr.install(next.language ?? "ko");
  }
  if (typeof body.agent_name === "string" && body.agent_name.trim()) {
    next.agent_name = body.agent_name.trim().slice(0, 64);
  }

  if ("call_mode" in body) {
    const mode = normalizeVoiceCallMode(body.call_mode);
    if (!mode) {
      throw new RequestValidationError("call_mode는 pipeline 또는 realtime 이어야 합니다.");
    }
    next.call_mode = mode;
  }
  if ("realtime_model" in body) {
    if (typeof body.realtime_model !== "string") {
      throw new RequestValidationError("realtime_model은 문자열이어야 합니다.");
    }
    const rm = body.realtime_model.trim();
    if (rm.length > 120) {
      throw new RequestValidationError("realtime_model은 120자 이하여야 합니다.");
    }
    next.realtime_model = rm;
  }
  if ("realtime_voice" in body) {
    if (typeof body.realtime_voice !== "string") {
      throw new RequestValidationError("realtime_voice는 문자열이어야 합니다.");
    }
    const rv = body.realtime_voice.trim();
    if (rv.length > 64) {
      throw new RequestValidationError("realtime_voice는 64자 이하여야 합니다.");
    }
    next.realtime_voice = rv;
  }
  if ("call_auto_summary" in body) {
    if (typeof body.call_auto_summary !== "boolean") {
      throw new RequestValidationError("call_auto_summary는 boolean이어야 합니다.");
    }
    next.call_auto_summary = body.call_auto_summary;
  }
  if ("call_auto_task" in body) {
    if (typeof body.call_auto_task !== "boolean") {
      throw new RequestValidationError("call_auto_task는 boolean이어야 합니다.");
    }
    next.call_auto_task = body.call_auto_task;
  }
  if ("save_transcript" in body) {
    if (typeof body.save_transcript !== "boolean") {
      throw new RequestValidationError("save_transcript는 boolean이어야 합니다.");
    }
    next.save_transcript = body.save_transcript;
  }
  if ("call_task_mode" in body) {
    const mode = normalizeVoiceCallTaskMode(body.call_task_mode);
    if (!mode) {
      throw new RequestValidationError("call_task_mode는 off, auto_create, proposal_review 중 하나여야 합니다.");
    }
    next.call_task_mode = mode;
  }
  if ((next.call_task_mode ?? "") === "proposal_review" && next.save_transcript !== true) {
    throw new RequestValidationError("proposal_review requires explicit save_transcript consent");
  }
  if ("false_interruption_timeout" in body) {
    if (typeof body.false_interruption_timeout !== "number" || !Number.isFinite(body.false_interruption_timeout)) {
      throw new RequestValidationError("false_interruption_timeout은 finite number여야 합니다.");
    }
    next.false_interruption_timeout = clampFalseInterruptionTimeout(body.false_interruption_timeout);
  }

  db.run(
    "INSERT INTO hub_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
    [VOICE_SETTINGS_KEY, JSON.stringify(next)],
  );
  const effective = getVoiceSttConfig();
  syncVoiceEnvFile(effective);
  return Response.json({ ok: true, ...publicVoiceSttConfig() });
}

function clearVoiceSttConfig() {
  db.run("DELETE FROM hub_settings WHERE key = ?", [VOICE_SETTINGS_KEY]);
  const effective = getVoiceSttConfig();
  syncVoiceEnvFile(effective);
  return Response.json({ ok: true, ...publicVoiceSttConfig() });
}

function base64UrlEncode(input: string | Buffer): string {
  return Buffer.from(input).toString("base64url");
}

interface VoicePresetItem {
  id: string;
  name: string;
  label_ko: string;
  label_en: string;
  gender?: "female" | "male" | "neutral";
  category?: string;
  preview_url?: string;
}

const VOICE_PRESETS_BY_PROVIDER: Record<CloudTtsProvider, VoicePresetItem[]> = {
  elevenlabs: [
    { id: "21m00Tcm4TlvDq8ikWAM", name: "Rachel", label_ko: "Rachel · 차분한 여성", label_en: "Rachel · Calm Female", gender: "female", category: "preset" },
    { id: "pNInz6obpgDQGcFmaJgB", name: "Adam", label_ko: "Adam · 묵직한 남성", label_en: "Adam · Deep Male", gender: "male", category: "preset" },
    { id: "EXAVITQu4vr4xnSDxMaL", name: "Sarah", label_ko: "Sarah · 부드러운 여성", label_en: "Sarah · Soft Female", gender: "female", category: "preset" },
    { id: "ErXwobaYiN019PkySvjV", name: "Antoni", label_ko: "Antoni · 또렷한 남성", label_en: "Antoni · Crisp Male", gender: "male", category: "preset" },
    { id: "MF3mGyEYCl7XYWbV9V6O", name: "Elli", label_ko: "Elli · 밝은 여성", label_en: "Elli · Bright Female", gender: "female", category: "preset" },
    { id: "TxGEqnHWrfWFTfGW9XjX", name: "Josh", label_ko: "Josh · 젊은 남성", label_en: "Josh · Energetic Male", gender: "male", category: "preset" },
    { id: "AZnzlk1XvdvUeBnXmlld", name: "Domi", label_ko: "Domi · 강단 있는 여성", label_en: "Domi · Confident Female", gender: "female", category: "preset" },
    { id: "VR6AewLTigWG4xSOukaG", name: "Arnold", label_ko: "Arnold · 신뢰감 남성", label_en: "Arnold · Authoritative Male", gender: "male", category: "preset" },
  ],
  openai: [
    { id: "coral", name: "Coral", label_ko: "Coral · 따뜻한 톤", label_en: "Coral · Warm", gender: "female", category: "preset" },
    { id: "onyx", name: "Onyx", label_ko: "Onyx · 묵직한 남성", label_en: "Onyx · Deep Male", gender: "male", category: "preset" },
    { id: "nova", name: "Nova", label_ko: "Nova · 밝은 여성", label_en: "Nova · Bright Female", gender: "female", category: "preset" },
    { id: "echo", name: "Echo", label_ko: "Echo · 차분한 남성", label_en: "Echo · Calm Male", gender: "male", category: "preset" },
    { id: "shimmer", name: "Shimmer", label_ko: "Shimmer · 부드러운 여성", label_en: "Shimmer · Soft Female", gender: "female", category: "preset" },
    { id: "ash", name: "Ash", label_ko: "Ash · 또렷한 중성", label_en: "Ash · Crisp Neutral", gender: "neutral", category: "preset" },
  ],
  google: [
    { id: "ko-KR-Neural2-A", name: "Neural2-A", label_ko: "Neural2-A · 차분한 여성", label_en: "Neural2-A · Calm Female", gender: "female", category: "preset" },
    { id: "ko-KR-Neural2-C", name: "Neural2-C", label_ko: "Neural2-C · 신뢰감 남성", label_en: "Neural2-C · Deep Male", gender: "male", category: "preset" },
    { id: "ko-KR-Neural2-B", name: "Neural2-B", label_ko: "Neural2-B · 밝은 여성", label_en: "Neural2-B · Bright Female", gender: "female", category: "preset" },
    { id: "ko-KR-Wavenet-D", name: "Wavenet-D", label_ko: "Wavenet-D · 또렷한 남성", label_en: "Wavenet-D · Crisp Male", gender: "male", category: "preset" },
  ],
  deepgram: [
    { id: "aura-2-thalia-en", name: "Thalia", label_ko: "Thalia · 밝은 여성", label_en: "Thalia · Bright Female", gender: "female", category: "preset" },
    { id: "aura-2-apollo-en", name: "Apollo", label_ko: "Apollo · 차분한 남성", label_en: "Apollo · Calm Male", gender: "male", category: "preset" },
    { id: "aura-2-luna-en", name: "Luna", label_ko: "Luna · 부드러운 여성", label_en: "Luna · Soft Female", gender: "female", category: "preset" },
    { id: "aura-2-orion-en", name: "Orion", label_ko: "Orion · 묵직한 남성", label_en: "Orion · Deep Male", gender: "male", category: "preset" },
  ],
};

function stablePeerHash(peerId: string): number {
  let h = 2166136261;
  for (let i = 0; i < peerId.length; i++) {
    h ^= peerId.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return Math.abs(h >>> 0);
}

function pickDefaultVoiceForPeer(peerId: string, provider: VoiceTtsProvider): VoicePresetItem {
  const effectiveProv: CloudTtsProvider = provider === "device" ? "elevenlabs" : provider;
  const list = VOICE_PRESETS_BY_PROVIDER[effectiveProv] ?? VOICE_PRESETS_BY_PROVIDER.elevenlabs;
  return list[stablePeerHash(peerId || "default") % list.length];
}

function resolvePeerVoice(
  peer: { id: string; voice_id?: string | null; voice_label?: string | null; voice_provider?: string | null },
  cfg: VoiceSttConfig,
): { voice_id: string; voice_label: string; voice_provider: VoiceTtsProvider } {
  const customProv = normalizeCloudTtsProvider(peer.voice_provider);
  const provider: VoiceTtsProvider = customProv ?? cfg.ttsProvider;
  const customId = (peer.voice_id ?? "").trim();
  if (customId) {
    const known = (VOICE_PRESETS_BY_PROVIDER[provider === "device" ? "elevenlabs" : provider] ?? [])
      .find((v) => v.id === customId);
    const label = (peer.voice_label ?? "").trim() || known?.label_ko || customId;
    return { voice_id: customId, voice_label: label, voice_provider: provider };
  }
  const preset = pickDefaultVoiceForPeer(peer.id, provider);
  return {
    voice_id: preset.id,
    voice_label: preset.label_ko,
    voice_provider: provider,
  };
}

let cachedElevenLabsVoices: { keyHash: string; fetchedAt: number; voices: VoicePresetItem[] } | null = null;

async function handleListVoiceCatalog() {
  const cfg = getVoiceSttConfig();
  const activeProvider: CloudTtsProvider = cfg.ttsProvider === "device" ? "elevenlabs" : cfg.ttsProvider;
  const presets = VOICE_PRESETS_BY_PROVIDER[activeProvider] ?? VOICE_PRESETS_BY_PROVIDER.elevenlabs;
  let customVoices: VoicePresetItem[] = [];
  let libraryError = "";

  if (cfg.ttsProvider === "elevenlabs" && cfg.ttsApiKey) {
    const keyHash = createHash("sha256").update(cfg.ttsApiKey).digest("hex").slice(0, 16);
    const now = Date.now();
    if (cachedElevenLabsVoices && cachedElevenLabsVoices.keyHash === keyHash && now - cachedElevenLabsVoices.fetchedAt < 5 * 60_000) {
      customVoices = cachedElevenLabsVoices.voices;
    } else {
      const base = (cfg.ttsBaseUrl || defaultTtsBaseUrl("elevenlabs")).replace(/\/+$/, "");
      try {
        const res = await fetch(`${base}/v1/voices`, {
          method: "GET",
          headers: { "xi-api-key": cfg.ttsApiKey, "Accept": "application/json" },
          signal: AbortSignal.timeout(7000),
        });
        if (res.ok) {
          const data = await res.json() as { voices?: Array<Record<string, unknown>> };
          const items = Array.isArray(data?.voices) ? data.voices : [];
          customVoices = items
            .map((v) => {
              const id = typeof v.voice_id === "string" ? v.voice_id.trim() : "";
              const name = typeof v.name === "string" ? v.name.trim() : "";
              if (!id || !name) return null;
              const category = typeof v.category === "string" ? v.category.trim() : "library";
              const labels = (v.labels && typeof v.labels === "object") ? (v.labels as Record<string, unknown>) : {};
              const desc = [labels.gender, labels.accent, labels.description].filter((x) => typeof x === "string" && x.trim()).slice(0, 2).join(" · ");
              return {
                id,
                name,
                label_ko: desc ? `${name} · ${desc}` : name,
                label_en: desc ? `${name} · ${desc}` : name,
                category,
                preview_url: typeof v.preview_url === "string" ? v.preview_url : undefined,
              } as VoicePresetItem;
            })
            .filter((x): x is VoicePresetItem => x !== null)
            .slice(0, 80);
          cachedElevenLabsVoices = { keyHash, fetchedAt: now, voices: customVoices };
        } else {
          libraryError = `ElevenLabs voices HTTP ${res.status}`;
        }
      } catch (err) {
        libraryError = err instanceof Error ? err.message : String(err);
      }
    }
  }

  return Response.json({
    ok: true,
    provider: cfg.ttsProvider,
    tts_enabled: cfg.ttsEnabled,
    presets,
    custom_voices: customVoices,
    ...(libraryError ? { library_error: libraryError } : {}),
  });
}

function mintLiveKitCallToken(body: Record<string, unknown>) {
  const cfg = getVoiceSttConfig();
  const rawPeerId = typeof body.peer_id === "string" ? body.peer_id.trim() : "";
  if (!rawPeerId) {
    throw new RequestValidationError("peer_id is required to start a voice call");
  }
  const hubBotTarget = isHubBotTargetAddress(rawPeerId);
  let target: Pick<PeerWithAlias, "id" | "alias" | "alias_custom" | "host_id" | "agent_id">;
  if (hubBotTarget) {
    const hubBotConfig = loadHubBotConfig(hubBotSettingStore);
    if (deriveHubBotMode(hubBotConfig) !== "autonomous") {
      return Response.json(
        {
          ok: false,
          error: "hubbot_not_autonomous",
          message: "허브봇에 AI 두뇌(API 키 또는 구독 인증)를 연결해야 음성 통화를 시작할 수 있습니다.",
        },
        { status: 409 },
      );
    }
    target = { id: HUBBOT_ID, alias: HUBBOT_NAME, host_id: null, agent_id: null };
    touchHubBotVoiceCallTtl();
  } else {
    const resolved = resolveRecipient(rawPeerId) ?? getPeer(rawPeerId);
    if (!resolved) {
      throw new PeerNotFoundError(`Peer ${rawPeerId} not found`);
    }
    target = resolved;
  }
  const human = resolvePrimaryHumanRecipient();
  const chatRoomId = typeof body.room_id === "string" && body.room_id.trim()
    ? body.room_id.trim().slice(0, 80)
    : `direct:${target.id}`;

  const agentRow = target.host_id && target.agent_id
    ? (db.query("SELECT name FROM host_agents WHERE host_id = ? AND agent_id = ?").get(target.host_id, target.agent_id) as { name: string } | null)
    : null;
  const peerLabel = (target.alias_custom && target.alias?.trim())
    ? target.alias.trim()
    : (agentRow?.name || target.alias || target.id);

  const peerVoiceRow = db.query("SELECT id, voice_id, voice_label, voice_provider FROM peers WHERE id = ?").get(target.id) as {
    id: string; voice_id?: string | null; voice_label?: string | null; voice_provider?: string | null;
  } | null;
  const resolvedVoice = resolvePeerVoice(peerVoiceRow ?? { id: target.id }, cfg);
  const voiceId = typeof body.voice_id === "string" && body.voice_id.trim()
    ? body.voice_id.trim().slice(0, 128)
    : resolvedVoice.voice_id;
  const voiceLabel = typeof body.voice_label === "string" && body.voice_label.trim()
    ? body.voice_label.trim().slice(0, 96)
    : resolvedVoice.voice_label;
  const reqLang = typeof body.language === "string" && body.language.trim()
    ? body.language.trim().slice(0, 16)
    : cfg.language;
  let callMode = cfg.callMode;
  if ("call_mode" in body) {
    const override = normalizeVoiceCallMode(body.call_mode);
    if (!override) {
      throw new RequestValidationError("call_mode는 pipeline 또는 realtime 이어야 합니다.");
    }
    callMode = override;
  }
  const workerOnline = isVoiceWorkerOnline(cfg.agentName);

  if (!cfg.livekitEnabled) {
    // LiveKit is not configured: the call is disabled. Existing voice tests pin
    // mode "turn" here, so callers gate on call_enabled/livekit_enabled instead
    // of silently starting a broken WebRTC call.
    return Response.json({
      ok: true,
      mode: "turn",
      call_enabled: false,
      livekit_enabled: false,
      worker_online: false,
      tts_enabled: cfg.ttsEnabled,
      peer_id: target.id,
      peer_label: peerLabel,
      human_id: human.id,
      chat_room_id: chatRoomId,
      voice_id: voiceId,
      voice_label: voiceLabel,
      voice_provider: resolvedVoice.voice_provider,
      language: reqLang,
      call_mode: callMode,
      realtime_model: cfg.realtimeModel,
      call_auto_summary: cfg.callAutoSummary,
      call_auto_task: cfg.callAutoTask,
      save_transcript: cfg.saveTranscript,
      call_task_mode: cfg.callTaskMode,
    });
  }

  const reqIdentity = typeof body.identity === "string" && body.identity.trim()
    ? body.identity.trim().replace(/[^A-Za-z0-9_.:-]/g, "").slice(0, 48)
    : `caller-${randomBytes(4).toString("hex")}`;
  const room = `call-${target.id.replace(/[^A-Za-z0-9_-]/g, "")}-${Date.now().toString(36)}-${randomBytes(3).toString("hex")}`;
  const nowSec = Math.floor(Date.now() / 1000);
  const expSec = nowSec + 1800; // 30 minutes
  const meta: Record<string, string | number | boolean> = {
    mode: "call",
    peer_id: target.id,
    peer_label: peerLabel,
    human_id: human.id,
    chat_room_id: chatRoomId,
    model: cfg.model,
    language: reqLang,
    voice_id: voiceId,
    voice_label: voiceLabel,
    voice_provider: resolvedVoice.voice_provider,
    tts_model: cfg.ttsModel || (resolvedVoice.voice_provider !== "device" ? defaultTtsModel(resolvedVoice.voice_provider) : ""),
    call_mode: callMode,
    realtime_model: cfg.realtimeModel,
    realtime_voice: cfg.realtimeVoice,
    call_auto_summary: cfg.callAutoSummary,
    call_auto_task: cfg.callAutoTask,
    save_transcript: cfg.saveTranscript,
    call_task_mode: cfg.callTaskMode,
    false_interruption_timeout: cfg.falseInterruptionTimeout,
  };
  const token = signLiveKitJwt(cfg.apiKey, cfg.apiSecret, {
    sub: reqIdentity,
    name: human.alias || reqIdentity,
    jti: reqIdentity,
    nbf: nowSec - 5,
    exp: expSec,
    video: {
      roomJoin: true,
      room,
      canPublish: true,
      canSubscribe: true,
      canPublishData: true,
    },
    roomConfig: {
      agents: [
        {
          agentName: cfg.agentName,
          metadata: JSON.stringify(meta),
        },
      ],
    },
  });
  return Response.json({
    ok: true,
    mode: "livekit",
    call_enabled: true,
    livekit_enabled: true,
    worker_online: workerOnline,
    tts_enabled: cfg.ttsEnabled,
    url: cfg.url,
    token,
    room,
    identity: reqIdentity,
    model: cfg.model,
    language: reqLang,
    agent_name: cfg.agentName,
    peer_id: target.id,
    peer_label: peerLabel,
    human_id: human.id,
    chat_room_id: chatRoomId,
    voice_id: voiceId,
    voice_label: voiceLabel,
    voice_provider: resolvedVoice.voice_provider,
    call_mode: callMode,
    realtime_model: cfg.realtimeModel,
    call_auto_summary: cfg.callAutoSummary,
    call_auto_task: cfg.callAutoTask,
    expires_at: new Date(expSec * 1000).toISOString(),
  });
}

function signLiveKitJwt(
  apiKey: string,
  apiSecret: string,
  payload: Record<string, unknown>,
): string {
  const header = base64UrlEncode(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const claims = base64UrlEncode(JSON.stringify({ iss: apiKey, ...payload }));
  const signingInput = `${header}.${claims}`;
  const sig = createHmac("sha256", apiSecret).update(signingInput).digest("base64url");
  return `${signingInput}.${sig}`;
}

function mintLiveKitSttToken(body: Record<string, unknown>) {
  const cfg = getVoiceSttConfig();
  if (!cfg.livekitEnabled) {
    return Response.json(
      {
        ok: false,
        error: "livekit_not_configured",
        message: "LiveKit STT is not configured on this hub (set LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET).",
      },
      { status: 503 },
    );
  }
  const reqLang = typeof body.language === "string" && body.language.trim()
    ? body.language.trim().slice(0, 16)
    : cfg.language;
  const reqIdentity = typeof body.identity === "string" && body.identity.trim()
    ? body.identity.trim().replace(/[^A-Za-z0-9_.:-]/g, "").slice(0, 48)
    : `user-${randomBytes(4).toString("hex")}`;
  const room = `stt-${Date.now().toString(36)}-${randomBytes(4).toString("hex")}`;
  const nowSec = Math.floor(Date.now() / 1000);
  const expSec = nowSec + 600;
  const meta: Record<string, string> = {
    model: cfg.model,
    language: reqLang,
  };
  if (typeof body.room_id === "string" && body.room_id.trim()) {
    meta.chat_room_id = body.room_id.trim().slice(0, 64);
  }
  const token = signLiveKitJwt(cfg.apiKey, cfg.apiSecret, {
    sub: reqIdentity,
    name: reqIdentity,
    jti: reqIdentity,
    nbf: nowSec - 5,
    exp: expSec,
    video: {
      roomJoin: true,
      room,
      canPublish: true,
      canSubscribe: true,
      canPublishData: true,
    },
    roomConfig: {
      agents: [
        {
          agentName: cfg.agentName,
          metadata: JSON.stringify(meta),
        },
      ],
    },
  });
  return Response.json({
    ok: true,
    url: cfg.url,
    token,
    room,
    identity: reqIdentity,
    model: cfg.model,
    language: reqLang,
    agent_name: cfg.agentName,
    expires_at: new Date(expSec * 1000).toISOString(),
  });
}

async function testDirectSttConfig(
  provider: DirectSttProvider,
  apiKey: string,
  model: string,
  baseUrlOverride: string,
) {
  const label = provider === "deepgram"
    ? "Deepgram"
    : provider === "elevenlabs"
      ? "ElevenLabs Scribe"
      : provider === "groq"
        ? "Groq Whisper"
        : provider === "cohere"
          ? "Cohere Transcribe 2"
          : "OpenAI Whisper";

  if (!apiKey) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: true,
      provider,
      latency_ms: 0,
      agent_name: "direct",
      model,
      detail: `${label} API Key를 입력해 주세요.`,
    });
  }

  const base = (baseUrlOverride || defaultDirectSttBaseUrl(provider)).replace(/\/+$/, "");
  const probeUrl = provider === "deepgram"
    ? `${base}/v1/projects`
    : provider === "elevenlabs"
      ? `${base}/v1/user`
      : provider === "cohere"
        ? `${base}/v2/models?page_size=1`
        : `${base}/v1/models`;
  const headers: Record<string, string> = { "Accept": "application/json" };
  if (provider === "deepgram") {
    headers["Authorization"] = `Token ${apiKey}`;
  } else if (provider === "elevenlabs") {
    headers["xi-api-key"] = apiKey;
  } else {
    headers["Authorization"] = `Bearer ${apiKey}`;
  }

  const startedAt = Date.now();
  let ok = false;
  let errorDetail = "";
  try {
    const res = await fetch(probeUrl, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(6000),
    });
    if (res.ok) {
      ok = true;
    } else if (res.status === 401 || res.status === 403) {
      errorDetail = `${label} API Key가 올바르지 않습니다 (HTTP ${res.status}).`;
    } else {
      const txt = (await res.text().catch(() => "")).trim().slice(0, 140);
      errorDetail = `${label} 서버 응답 오류 (HTTP ${res.status}${txt ? `: ${txt}` : ""})`;
    }
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    errorDetail = `${label} 서버에 연결할 수 없습니다: ${msg}`;
  }
  const latencyMs = Math.max(1, Date.now() - startedAt);

  if (!ok) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: true,
      provider,
      latency_ms: latencyMs,
      agent_name: "direct",
      model,
      detail: errorDetail,
    });
  }

  return Response.json({
    ok: true,
    server_auth_ok: true,
    worker_online: true,
    provider,
    latency_ms: latencyMs,
    agent_name: "direct",
    model,
    detail: `${label} API 키 인증 성공 (${latencyMs}ms) — 별도 워커 없이 바로 사용 가능합니다!`,
  });
}

// ---------------------------------------------------------------------------
// A10 voice transcript persistence + evidence-backed task proposals
// ---------------------------------------------------------------------------

type VoiceTranscriptSource = "livekit" | "telephony" | "transcribe";
type VoiceTranscriptProvenance = "verbatim" | "relay_summary" | "transcribe_plain";
type VoiceTranscriptTimingMode = "measured" | "approximate_point" | "unavailable";

interface VoiceTranscriptRow {
  id: number;
  call_key: string;
  owner_scope: string;
  room_id: string;
  source: VoiceTranscriptSource;
  provenance: VoiceTranscriptProvenance;
  timing_mode: VoiceTranscriptTimingMode;
  started_at: string | null;
  ended_at: string | null;
  summary: string | null;
  segments_json: string;
  incomplete: number;
  created_at: string;
}

interface VoiceTaskProposalRow {
  id: number;
  transcript_id: number;
  rule_key: string;
  title: string;
  description: string | null;
  suggested_bot_id: string | null;
  suggested_priority: string;
  evidence_quote: string;
  evidence_segment_seq: number;
  status: "pending" | "accepted" | "updated" | "dismissed";
  result_task_id: number | null;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
}

interface VoiceSegmentInput {
  seq: number;
  speaker: string;
  role: string;
  text: string;
  start_ms: number | null;
  end_ms: number | null;
  provenance: VoiceTranscriptProvenance | null;
}

interface VoiceProposalInput {
  rule_key: string;
  title: string;
  description: string;
  suggested_bot_id: string | null;
  suggested_priority: TaskPriority;
  evidence_quote: string;
  evidence_segment_seq: number;
}

const VOICE_TRANSCRIPT_INTAKE_MAX_BYTES = 512 * 1024;
const VOICE_PROPOSAL_DECIDE_MAX_BYTES = 16 * 1024;
const VOICE_TRANSCRIPT_MAX_SEGMENTS = 256;
const VOICE_SEGMENT_MAX_BYTES = 4 * 1024;
const VOICE_SEGMENTS_TOTAL_MAX_BYTES = 256 * 1024;
const VOICE_SUMMARY_MAX_BYTES = 8 * 1024;
const VOICE_SPEAKER_MAX_BYTES = 64;
const VOICE_ID_MAX_BYTES = 160;
const VOICE_MAX_PROPOSALS = 10;
const VOICE_QUOTE_MAX_BYTES = 512;
const VOICE_SCOPE_RETAINED_MAX_BYTES = 16 * 1024 * 1024;
const VOICE_GLOBAL_RETAINED_MAX_BYTES = 64 * 1024 * 1024;
const VOICE_TRANSCRIPT_TTL_MS = 30 * 24 * 3_600_000;

function voiceBoundedId(value: unknown, field: string): string {
  if (typeof value !== "string" || !value.trim()) throw new RequestValidationError(`${field} is required`);
  const clean = value.trim();
  if (utf8Bytes(clean) > VOICE_ID_MAX_BYTES) throw new RequestValidationError(`${field} must be at most 160 bytes`);
  return clean;
}

function voiceOptionalInstant(value: unknown, field: string): string | null {
  if (value === undefined || value === null || value === "") return null;
  return normalizeCanonicalInstant(value, field);
}

function voiceTranscriptProvenance(value: unknown, fallback: VoiceTranscriptProvenance = "verbatim"): VoiceTranscriptProvenance {
  if (value === undefined || value === null || value === "") return fallback;
  const clean = String(value).trim();
  if (clean !== "verbatim" && clean !== "relay_summary" && clean !== "transcribe_plain") {
    throw new RequestValidationError("provenance must be verbatim, relay_summary, or transcribe_plain");
  }
  return clean;
}

function voiceTimingMode(value: unknown, fallback: VoiceTranscriptTimingMode = "unavailable"): VoiceTranscriptTimingMode {
  if (value === undefined || value === null || value === "") return fallback;
  const clean = String(value).trim();
  if (clean !== "measured" && clean !== "approximate_point" && clean !== "unavailable") {
    throw new RequestValidationError("timing_mode must be measured, approximate_point, or unavailable");
  }
  return clean;
}

function normalizeVoiceSegments(value: unknown, startedAt: string | null, endedAt: string | null): VoiceSegmentInput[] {
  if (!Array.isArray(value)) throw new RequestValidationError("segments must be an array");
  if (value.length > VOICE_TRANSCRIPT_MAX_SEGMENTS) throw new RequestValidationError("segments must contain at most 256 entries");
  const actualDurationMs = startedAt && endedAt ? Math.max(0, Date.parse(endedAt) - Date.parse(startedAt)) : 86_400_000;
  const maxOffset = Math.min(actualDurationMs || 86_400_000, 86_400_000);
  const out: VoiceSegmentInput[] = [];
  let previousSeq = 0;
  let totalBytes = 0;
  for (const item of value) {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new RequestValidationError("segments entries must be objects");
    const raw = item as Record<string, unknown>;
    const seq = typeof raw.seq === "number" ? raw.seq : Number(raw.seq);
    if (!Number.isInteger(seq) || seq <= 0 || seq <= previousSeq) {
      throw new RequestValidationError("segment seq values must be positive increasing integers");
    }
    previousSeq = seq;
    const speaker = typeof raw.speaker === "string" ? raw.speaker.trim() : "";
    if (!speaker) throw new RequestValidationError("segment speaker is required");
    if (utf8Bytes(speaker) > VOICE_SPEAKER_MAX_BYTES) throw new RequestValidationError("segment speaker must be at most 64 bytes");
    const role = typeof raw.role === "string" && raw.role.trim() ? raw.role.trim().toLowerCase() : speaker.toLowerCase();
    const text = typeof raw.text === "string" ? raw.text.trim() : "";
    if (!text) throw new RequestValidationError("segment text must be non-empty");
    const textBytes = utf8Bytes(text);
    if (textBytes > VOICE_SEGMENT_MAX_BYTES) throw new RequestValidationError("segment text must be at most 4 KiB");
    totalBytes += textBytes;
    if (totalBytes > VOICE_SEGMENTS_TOTAL_MAX_BYTES) throw new RequestValidationError("serialized segments must be at most 256 KiB");
    const readOffset = (v: unknown, field: string): number | null => {
      if (v === undefined || v === null || v === "") return null;
      const n = typeof v === "number" ? v : Number(v);
      if (!Number.isInteger(n) || n < 0 || n > maxOffset) throw new RequestValidationError(`${field} must be an integer within the call duration`);
      return n;
    };
    const startMs = readOffset(raw.start_ms, "start_ms");
    const endMs = readOffset(raw.end_ms, "end_ms");
    if ((startMs === null) !== (endMs === null)) throw new RequestValidationError("start_ms and end_ms must be supplied together");
    if (startMs !== null && endMs !== null && startMs > endMs) throw new RequestValidationError("start_ms must be <= end_ms");
    out.push({
      seq,
      speaker,
      role,
      text,
      start_ms: startMs,
      end_ms: endMs,
      provenance: raw.provenance === undefined || raw.provenance === null ? null : voiceTranscriptProvenance(raw.provenance),
    });
  }
  return out;
}

function serializeVoiceSegments(segments: VoiceSegmentInput[]): string {
  return JSON.stringify(segments.map((segment) => ({
    seq: segment.seq,
    speaker: segment.speaker,
    role: segment.role,
    text: segment.text,
    start_ms: segment.start_ms,
    end_ms: segment.end_ms,
    ...(segment.provenance ? { provenance: segment.provenance } : {}),
  })));
}

function parseVoiceSegmentsJson(raw: string): VoiceSegmentInput[] {
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed as VoiceSegmentInput[] : [];
  } catch {
    return [];
  }
}

function isEligibleVoiceEvidenceSegment(segment: VoiceSegmentInput, transcriptProvenance: VoiceTranscriptProvenance): boolean {
  const provenance = segment.provenance ?? transcriptProvenance;
  if (provenance !== "verbatim") return false;
  const role = (segment.role || segment.speaker).toLowerCase();
  return !/(bot|assistant|model|agent|hubbot|system|ai)/i.test(role);
}

function clipVoiceProposalTitle(text: string): string {
  const clean = text.replace(/\s+/g, " ").trim();
  return Array.from(clean).slice(0, 100).join("") || "음성 작업 제안";
}

function extractVoiceProposals(segments: VoiceSegmentInput[], transcriptProvenance: VoiceTranscriptProvenance): VoiceProposalInput[] {
  const proposals: VoiceProposalInput[] = [];
  const seen = new Set<string>();
  for (const segment of segments) {
    if (!isEligibleVoiceEvidenceSegment(segment, transcriptProvenance)) continue;
    const lines = segment.text.split(/\n+/).map((line) => line.trim()).filter(Boolean);
    for (const line of lines) {
      let actionText = "";
      const explicit = /^(?:작업|task|todo)\s*[:\-–]\s*(.+)$/i.exec(line);
      const createMatch = /(?:작업(?:을|를)?\s*(?:만들어|생성해)\s*(?:줘|주세요)?|create\s+(?:a\s+)?task)\s*[:\-–]?\s*(.+)/i.exec(line);
      if (explicit) actionText = explicit[1].trim();
      else if (createMatch) actionText = createMatch[1].trim();
      if (!actionText) continue;
      const quote = line;
      if (!quote || utf8Bytes(quote) > VOICE_QUOTE_MAX_BYTES) continue;
      const dedupe = `${segment.seq}:explicit_task_intent`;
      if (seen.has(dedupe)) continue;
      seen.add(dedupe);
      proposals.push({
        rule_key: "explicit_task_intent",
        title: clipVoiceProposalTitle(actionText),
        description: `음성 통화에서 사용자 승인을 기다리는 작업 제안입니다. 근거 발화는 제안 상세에서 확인합니다.`,
        suggested_bot_id: null,
        suggested_priority: "normal",
        evidence_quote: quote,
        evidence_segment_seq: segment.seq,
      });
      break;
    }
    if (proposals.length >= VOICE_MAX_PROPOSALS) break;
  }
  return proposals;
}

function normalizeSuppliedVoiceProposals(value: unknown, segments: VoiceSegmentInput[], transcriptProvenance: VoiceTranscriptProvenance): VoiceProposalInput[] {
  if (value === undefined || value === null) return extractVoiceProposals(segments, transcriptProvenance);
  if (!Array.isArray(value)) throw new RequestValidationError("proposals must be an array");
  if (value.length > VOICE_MAX_PROPOSALS) throw new RequestValidationError("proposals must contain at most 10 entries");
  const out: VoiceProposalInput[] = [];
  const seen = new Set<string>();
  for (const item of value) {
    if (!item || typeof item !== "object" || Array.isArray(item)) throw new RequestValidationError("proposal entries must be objects");
    const raw = item as Record<string, unknown>;
    const ruleKey = voiceBoundedId(raw.rule_key, "rule_key");
    const seq = typeof raw.evidence_segment_seq === "number" ? raw.evidence_segment_seq : Number(raw.evidence_segment_seq);
    if (!Number.isInteger(seq) || seq <= 0) throw new RequestValidationError("evidence_segment_seq must be a positive integer");
    const segment = segments.find((entry) => entry.seq === seq);
    if (!segment || !isEligibleVoiceEvidenceSegment(segment, transcriptProvenance)) {
      throw new RequestValidationError("evidence_segment_seq must reference an eligible human verbatim segment");
    }
    const quote = typeof raw.evidence_quote === "string" ? raw.evidence_quote.trim() : "";
    if (!quote) throw new RequestValidationError("evidence_quote must be non-empty");
    if (utf8Bytes(quote) > VOICE_QUOTE_MAX_BYTES) throw new RequestValidationError("evidence_quote must be at most 512 bytes");
    if (!segment.text.includes(quote)) throw new RequestValidationError("evidence_quote must be an exact substring of its segment");
    const dedupe = `${seq}:${ruleKey}`;
    if (seen.has(dedupe)) continue;
    seen.add(dedupe);
    const suggestedBot = raw.suggested_bot_id === undefined || raw.suggested_bot_id === null || raw.suggested_bot_id === ""
      ? null
      : resolveBotScheduleBot(raw.suggested_bot_id).id;
    out.push({
      rule_key: ruleKey,
      title: clipVoiceProposalTitle(typeof raw.title === "string" ? raw.title : ""),
      description: typeof raw.description === "string" ? raw.description.trim().slice(0, 2000) : "",
      suggested_bot_id: suggestedBot,
      suggested_priority: normalizeTaskPriority(raw.suggested_priority, "normal"),
      evidence_quote: quote,
      evidence_segment_seq: seq,
    });
  }
  return out;
}

function voiceOwnerScope(source: VoiceTranscriptSource, roomId: string, recipientId?: string | null): string {
  if (source === "telephony" && recipientId) return `human:${recipientId}`;
  return "operator";
}

function assertVoiceRoomUsable(roomId: string): void {
  if (!roomId || roomId === "all") throw new RequestValidationError("a concrete non-public room_id is required");
  const room = db.query("SELECT id, deleted FROM chat_rooms WHERE id = ?").get(roomId) as { id: string; deleted: number } | null;
  if (room) {
    if (Number(room.deleted) === 1) throw new PeerNotFoundError(`Room ${roomId} not found`);
    return;
  }
  if (roomId.startsWith("direct:")) {
    const peerId = roomId.slice("direct:".length);
    if (peerId && getPeer(peerId)) return;
  }
  if (roomId.startsWith("task:")) {
    const taskId = Number(roomId.slice("task:".length));
    if (Number.isInteger(taskId) && getTaskById(taskId)) return;
  }
  throw new PeerNotFoundError(`Room ${roomId} not found`);
}

function deleteVoiceTranscriptsCascade(ids: number[]): void {
  if (!ids.length) return;
  const marks = ids.map(() => "?").join(",");
  db.transaction(() => {
    db.run(`DELETE FROM call_task_proposals WHERE transcript_id IN (${marks})`, ids);
    db.run(`DELETE FROM call_transcripts WHERE id IN (${marks})`, ids);
  })();
}

function pruneVoiceTranscriptStorage(incomingBytes = 0): void {
  const cutoff = new Date(Date.now() - VOICE_TRANSCRIPT_TTL_MS).toISOString();
  const expired = (db.query("SELECT id FROM call_transcripts WHERE created_at < ?").all(cutoff) as Array<{ id: number }>).map((row) => row.id);
  deleteVoiceTranscriptsCascade(expired);
  const rows = db.query("SELECT id, owner_scope, length(segments_json) + length(COALESCE(summary, '')) AS bytes FROM call_transcripts ORDER BY id ASC").all() as Array<{ id: number; owner_scope: string; bytes: number }>;
  let globalBytes = rows.reduce((sum, row) => sum + Number(row.bytes ?? 0), 0) + incomingBytes;
  const pruned: number[] = [];
  for (const row of rows) {
    if (globalBytes <= VOICE_GLOBAL_RETAINED_MAX_BYTES) break;
    pruned.push(row.id);
    globalBytes -= Number(row.bytes ?? 0);
  }
  deleteVoiceTranscriptsCascade(pruned);
}

function voiceTranscriptToPublic(row: VoiceTranscriptRow, full = false): Record<string, unknown> {
  const segments = parseVoiceSegmentsJson(row.segments_json);
  const out: Record<string, unknown> = {
    id: row.id,
    call_key: row.call_key,
    owner_scope: row.owner_scope,
    room_id: row.room_id,
    source: row.source,
    provenance: row.provenance,
    timing_mode: row.timing_mode,
    started_at: row.started_at,
    ended_at: row.ended_at,
    summary: full ? (row.summary ?? "") : (row.summary ?? "").slice(0, 500),
    incomplete: row.incomplete === 1,
    created_at: row.created_at,
    segment_count: segments.length,
  };
  if (full) out.segments = segments;
  return out;
}

function voiceProposalToPublic(row: VoiceTaskProposalRow): Record<string, unknown> {
  return {
    id: row.id,
    transcript_id: row.transcript_id,
    rule_key: row.rule_key,
    title: row.title,
    description: row.description ?? "",
    suggested_bot_id: row.suggested_bot_id,
    suggested_priority: row.suggested_priority,
    evidence_quote: row.evidence_quote,
    evidence_segment_seq: row.evidence_segment_seq,
    status: row.status,
    result_task_id: row.result_task_id,
    decided_by: row.decided_by,
    decided_at: row.decided_at,
    created_at: row.created_at,
  };
}

function getVoiceTranscriptRow(id: number): VoiceTranscriptRow | null {
  if (!Number.isInteger(id) || id <= 0) return null;
  return (db.query("SELECT * FROM call_transcripts WHERE id = ?").get(id) as VoiceTranscriptRow | null) ?? null;
}

function listVoiceProposals(transcriptId: number): VoiceTaskProposalRow[] {
  return db.query("SELECT * FROM call_task_proposals WHERE transcript_id = ? ORDER BY id ASC").all(transcriptId) as VoiceTaskProposalRow[];
}

function voiceTranscriptDetailPayload(row: VoiceTranscriptRow): Record<string, unknown> {
  return {
    ok: true,
    transcript: voiceTranscriptToPublic(row, true),
    proposals: listVoiceProposals(row.id).map(voiceProposalToPublic),
  };
}

function normalizedVoiceTranscriptInput(body: Record<string, unknown>): {
  callKey: string;
  roomId: string;
  source: VoiceTranscriptSource;
  provenance: VoiceTranscriptProvenance;
  timingMode: VoiceTranscriptTimingMode;
  startedAt: string | null;
  endedAt: string | null;
  summary: string;
  segments: VoiceSegmentInput[];
  segmentsJson: string;
  incomplete: boolean;
  skipProposals: boolean;
  proposals: VoiceProposalInput[];
} {
  const callKey = voiceBoundedId(body.call_key, "call_key");
  const roomId = voiceBoundedId(body.room_id, "room_id");
  assertVoiceRoomUsable(roomId);
  const sourceRaw = typeof body.source === "string" ? body.source.trim() : "";
  if (sourceRaw !== "livekit" && sourceRaw !== "telephony" && sourceRaw !== "transcribe") {
    throw new RequestValidationError("source must be livekit, telephony, or transcribe");
  }
  const provenance = voiceTranscriptProvenance(body.provenance, sourceRaw === "transcribe" ? "transcribe_plain" : "verbatim");
  const timingMode = voiceTimingMode(body.timing_mode, sourceRaw === "transcribe" ? "unavailable" : "approximate_point");
  const startedAt = voiceOptionalInstant(body.started_at, "started_at");
  const endedAt = voiceOptionalInstant(body.ended_at, "ended_at");
  if (startedAt && endedAt && Date.parse(startedAt) > Date.parse(endedAt)) {
    throw new RequestValidationError("started_at must be before or equal to ended_at");
  }
  const summary = typeof body.summary === "string" ? body.summary.trim() : "";
  if (utf8Bytes(summary) > VOICE_SUMMARY_MAX_BYTES) throw new RequestValidationError("summary must be at most 8 KiB");
  const segments = normalizeVoiceSegments(body.segments, startedAt, endedAt);
  if (!segments.length) throw new RequestValidationError("at least one non-empty segment is required");
  const segmentsJson = serializeVoiceSegments(segments);
  if (utf8Bytes(segmentsJson) > VOICE_SEGMENTS_TOTAL_MAX_BYTES) throw new RequestValidationError("serialized segments must be at most 256 KiB");
  const skipProposals = body.skip_proposals === true;
  const proposals = skipProposals ? [] : normalizeSuppliedVoiceProposals(body.proposals, segments, provenance);
  return {
    callKey,
    roomId,
    source: sourceRaw,
    provenance,
    timingMode,
    startedAt,
    endedAt,
    summary,
    segments,
    segmentsJson,
    incomplete: body.incomplete === true,
    skipProposals,
    proposals,
  };
}

function sameVoiceTranscriptPayload(row: VoiceTranscriptRow, input: ReturnType<typeof normalizedVoiceTranscriptInput>): boolean {
  return row.provenance === input.provenance
    && row.timing_mode === input.timingMode
    && row.started_at === input.startedAt
    && row.ended_at === input.endedAt
    && (row.summary ?? "") === input.summary
    && row.segments_json === input.segmentsJson
    && row.incomplete === (input.incomplete ? 1 : 0);
}

function saveVoiceTranscriptPayload(body: Record<string, unknown>, ownerScope = "operator"): { status: number; payload: Record<string, unknown> } {
  const input = normalizedVoiceTranscriptInput(body);
  pruneVoiceTranscriptStorage(utf8Bytes(input.segmentsJson) + utf8Bytes(input.summary));
  const hourAgo = new Date(Date.now() - 3_600_000).toISOString();
  const recent = db.query("SELECT COUNT(*) AS n FROM call_transcripts WHERE owner_scope = ? AND created_at >= ?").get(ownerScope, hourAgo) as { n: number };
  const existing = db.query("SELECT * FROM call_transcripts WHERE owner_scope = ? AND source = ? AND room_id = ? AND call_key = ?")
    .get(ownerScope, input.source, input.roomId, input.callKey) as VoiceTranscriptRow | null;
  if (existing) {
    if (!sameVoiceTranscriptPayload(existing, input)) {
      return { status: 409, payload: { ok: false, error: "conflict", message: "call_key was already used with a different transcript payload" } };
    }
    return { status: 200, payload: voiceTranscriptDetailPayload(existing) };
  }
  if (Number(recent.n ?? 0) >= 30) {
    return { status: 429, payload: { ok: false, error: "rate_limit_exceeded", message: "at most 30 transcripts per hour per scope" } };
  }
  const scopeBytes = db.query("SELECT COALESCE(SUM(length(segments_json) + length(COALESCE(summary, ''))), 0) AS bytes FROM call_transcripts WHERE owner_scope = ?")
    .get(ownerScope) as { bytes: number };
  if (Number(scopeBytes.bytes ?? 0) + utf8Bytes(input.segmentsJson) + utf8Bytes(input.summary) > VOICE_SCOPE_RETAINED_MAX_BYTES) {
    return { status: 413, payload: { ok: false, error: "retained_byte_budget_exceeded" } };
  }
  const now = new Date().toISOString();
  const transcriptId = db.transaction(() => {
    const inserted = db.run(
      `INSERT INTO call_transcripts
       (call_key, owner_scope, room_id, source, provenance, timing_mode, started_at, ended_at, summary, segments_json, incomplete, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      [input.callKey, ownerScope, input.roomId, input.source, input.provenance, input.timingMode, input.startedAt, input.endedAt, input.summary, input.segmentsJson, input.incomplete ? 1 : 0, now],
    );
    const tid = Number(inserted.lastInsertRowid);
    const seen = new Set<string>();
    for (const proposal of input.proposals) {
      const dedupe = `${proposal.evidence_segment_seq}:${proposal.rule_key}`;
      if (seen.has(dedupe)) continue;
      seen.add(dedupe);
      db.run(
        `INSERT OR IGNORE INTO call_task_proposals
         (transcript_id, rule_key, title, description, suggested_bot_id, suggested_priority, evidence_quote, evidence_segment_seq, status, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)`,
        [tid, proposal.rule_key, proposal.title, proposal.description, proposal.suggested_bot_id, proposal.suggested_priority, proposal.evidence_quote, proposal.evidence_segment_seq, now],
      );
    }
    return tid;
  })();
  const row = getVoiceTranscriptRow(transcriptId)!;
  return { status: 201, payload: voiceTranscriptDetailPayload(row) };
}

async function drainOversizedRequestBody(req: Request, drainCapBytes: number): Promise<boolean> {
  const stream = req.body;
  if (!stream) return true;
  const declaredLength = Number(req.headers.get("content-length") ?? "0");
  const hasDeclaredLength = Number.isFinite(declaredLength) && declaredLength > 0;
  const targetBytes = hasDeclaredLength ? Math.min(declaredLength, drainCapBytes) : drainCapBytes;
  const reader = stream.getReader();
  let drained = 0;
  try {
    while (drained < targetBytes) {
      const { done, value } = await reader.read();
      if (done) return true;
      drained += value?.byteLength ?? 0;
    }
    if (hasDeclaredLength && drained >= declaredLength) return true;
    await reader.cancel().catch(() => undefined);
    return false;
  } catch {
    await reader.cancel().catch(() => undefined);
    return false;
  }
}

async function readBoundedJsonObject(req: Request, maxBytes: number): Promise<Record<string, unknown>> {
  const contentLength = Number(req.headers.get("content-length") ?? "0");
  if (Number.isFinite(contentLength) && contentLength > maxBytes) {
    const drainCapBytes = Math.min(contentLength, maxBytes + 64 * 1024);
    const fullyDrained = await drainOversizedRequestBody(req, drainCapBytes);
    throw new RequestVolumeError("request body is too large", 413, !fullyDrained);
  }
  const raw = await req.text();
  if (utf8Bytes(raw) > maxBytes) throw new RequestVolumeError("request body is too large", 413);
  let parsed: unknown;
  try {
    parsed = raw.trim() ? JSON.parse(raw) : {};
  } catch {
    throw new RequestValidationError("Expected a JSON object");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new RequestValidationError("Expected a JSON object");
  return parsed as Record<string, unknown>;
}

async function handlePostVoiceTranscript(req: Request): Promise<Response> {
  const body = await readBoundedJsonObject(req, VOICE_TRANSCRIPT_INTAKE_MAX_BYTES);
  const result = saveVoiceTranscriptPayload(body, voiceOwnerScope((body.source as VoiceTranscriptSource) ?? "livekit", String(body.room_id ?? "")));
  return Response.json(result.payload, { status: result.status, headers: { "Cache-Control": "no-store" } });
}

function handleListVoiceTranscripts(url: URL): Response {
  const roomId = (url.searchParams.get("room_id") ?? "").trim();
  if (!roomId) throw new RequestValidationError("room_id is required");
  assertVoiceRoomUsable(roomId);
  const requested = Number(url.searchParams.get("limit") ?? "20");
  if (!Number.isInteger(requested) || requested <= 0) throw new RequestValidationError("limit must be a positive integer");
  const limit = Math.min(50, requested);
  const rows = db.query("SELECT * FROM call_transcripts WHERE room_id = ? ORDER BY created_at DESC, id DESC LIMIT ?")
    .all(roomId, limit) as VoiceTranscriptRow[];
  const transcripts = rows.map((row) => {
    const pending = db.query("SELECT COUNT(*) AS n FROM call_task_proposals WHERE transcript_id = ? AND status = 'pending'").get(row.id) as { n: number };
    return { ...voiceTranscriptToPublic(row, false), pending_proposals: Number(pending.n ?? 0) };
  });
  return Response.json({ ok: true, transcripts }, { headers: { "Cache-Control": "no-store" } });
}

function handleGetVoiceTranscript(id: number): Response {
  const row = getVoiceTranscriptRow(id);
  if (!row) return Response.json({ ok: false, error: "not_found" }, { status: 404 });
  assertVoiceRoomUsable(row.room_id);
  return Response.json(voiceTranscriptDetailPayload(row), { headers: { "Cache-Control": "no-store" } });
}

function validateVoiceProposalAssignees(raw: unknown): string[] {
  if (raw === undefined || raw === null || raw === "") return [];
  const assignees = normalizeTaskAssignees(raw);
  for (const id of assignees) {
    const peer = resolvePeer(id);
    if (!peer) throw new RequestValidationError("assignee_peer_id must resolve to a registered peer");
  }
  return assignees;
}

function transactionalUpdateTaskForVoiceProposal(taskId: number, body: Record<string, unknown>, actor: string): number {
  const existing = getTaskById(taskId);
  if (!existing) throw new RequestValidationError("task_id must reference an existing task");
  const title = typeof body.title === "string" && body.title.trim() ? body.title.trim().slice(0, 140) : existing.title;
  const description = typeof body.description === "string" ? body.description.trim().slice(0, 4000) : existing.description;
  const priority = "priority" in body ? normalizeTaskPriority(body.priority) : (existing.priority as TaskPriority);
  const assignees = ("assignee_peer_id" in body || "assignees" in body || "assignee" in body)
    ? validateVoiceProposalAssignees(body.assignee_peer_id ?? body.assignees ?? body.assignee)
    : parseRoomMembersJson(existing.assignees_json);
  const now = new Date().toISOString();
  const revision = Number(existing.revision ?? 1) + 1;
  db.run(
    `UPDATE tasks SET title = ?, description = ?, priority = ?, assignees_json = ?, updated_at = ?, revision = ?, version = version + 1 WHERE id = ?`,
    [title, description, priority, JSON.stringify(assignees), now, revision, taskId],
  );
  insertActivityEvent({
    kind: "task",
    objectKey: objectThreadKey("task", taskId),
    roomId: existing.room_id,
    actorId: actor,
    revision,
    summary: `음성 제안 반영: ${title}`,
    payload: { action: "voice_proposal_update", task_id: taskId },
  });
  return taskId;
}

async function handleDecideVoiceProposal(req: Request, id: number): Promise<Response> {
  if (!Number.isInteger(id) || id <= 0) throw new RequestValidationError("Invalid proposal id");
  const body = await readBoundedJsonObject(req, VOICE_PROPOSAL_DECIDE_MAX_BYTES);
  const action = typeof body.action === "string" ? body.action.trim().toLowerCase() : "";
  if (action !== "create" && action !== "update" && action !== "dismiss") {
    throw new RequestValidationError("action must be create, update, or dismiss");
  }
  const cfActor = await verifyCloudflareAccess(req).catch(() => null);
  const actor = cfActor || "dashboard";
  let flushNotifications: (() => void) | null = null;
  let responsePayload: Record<string, unknown>;
  try {
    db.transaction(() => {
      const proposal = db.query("SELECT * FROM call_task_proposals WHERE id = ?").get(id) as VoiceTaskProposalRow | null;
      if (!proposal) throw new PeerNotFoundError(`Proposal ${id} not found`);
      const transcript = getVoiceTranscriptRow(proposal.transcript_id);
      if (!transcript) throw new PeerNotFoundError("Transcript not found");
      assertVoiceRoomUsable(transcript.room_id);
      if (proposal.status !== "pending") throw new RequestConflictError("proposal was already decided");
      let resultTaskId: number | null = null;
      let nextStatus: "accepted" | "updated" | "dismissed" = "dismissed";
      if (action === "create") {
        const assignees = validateVoiceProposalAssignees(body.assignee_peer_id ?? body.assignees ?? proposal.suggested_bot_id);
        const createBody: Record<string, unknown> = {
          title: typeof body.title === "string" && body.title.trim() ? body.title.trim() : proposal.title,
          description: typeof body.description === "string" && body.description.trim()
            ? body.description.trim()
            : "음성 통화 작업 제안이 사용자 승인으로 생성되었습니다. 근거 발화는 권한이 있는 제안 상세에서 확인합니다.",
          room_id: transcript.room_id,
          dispatch: false,
          priority: normalizeTaskPriority(body.priority ?? proposal.suggested_priority, "normal"),
          assignees,
        };
        const created = handleCreateTask(createBody, actor, { deferNotifications: true });
        flushNotifications = created.flushNotifications ?? null;
        resultTaskId = created.task.id;
        nextStatus = "accepted";
      } else if (action === "update") {
        const numericTaskId = typeof body.task_id === "number" ? body.task_id : Number(body.task_id);
        if (!Number.isInteger(numericTaskId) || numericTaskId <= 0) throw new RequestValidationError("update requires a positive task_id");
        const target = getTaskById(numericTaskId);
        if (!target || target.room_id !== transcript.room_id) throw new RequestValidationError("update target task must belong to the transcript room");
        resultTaskId = transactionalUpdateTaskForVoiceProposal(numericTaskId, body, actor);
        nextStatus = "updated";
      }
      const now = new Date().toISOString();
      const updated = db.run(
        "UPDATE call_task_proposals SET status = ?, result_task_id = ?, decided_by = ?, decided_at = ? WHERE id = ? AND status = 'pending'",
        [nextStatus, resultTaskId, actor, now, id],
      );
      if (updated.changes !== 1) throw new RequestConflictError("proposal was already decided");
      responsePayload = {
        ok: true,
        proposal: voiceProposalToPublic({ ...proposal, status: nextStatus, result_task_id: resultTaskId, decided_by: actor, decided_at: now }),
        ...(resultTaskId ? { task: toTaskPublic(getTaskById(resultTaskId)!) } : {}),
      };
    })();
  } catch (err) {
    flushNotifications = null;
    throw err;
  }
  if (flushNotifications) flushNotifications();
  broadcastSnapshot();
  return Response.json(responsePayload!, { headers: { "Cache-Control": "no-store" } });
}

function voiceTranscribeJsonResponse(
  payload: Record<string, unknown>,
  transcript: string,
  saveOpts: { enabled: boolean; roomId: string; callKey: string },
): Response {
  const response = Response.json(payload);
  if (!saveOpts.enabled) return response;
  let saved = false;
  const cleanTranscript = transcript.trim();
  if (cleanTranscript) {
    try {
      const now = new Date().toISOString();
      const result = saveVoiceTranscriptPayload({
        call_key: saveOpts.callKey,
        room_id: saveOpts.roomId,
        source: "transcribe",
        provenance: "transcribe_plain",
        timing_mode: "unavailable",
        started_at: now,
        ended_at: now,
        summary: "",
        skip_proposals: true,
        segments: [{ seq: 1, speaker: "human", role: "human", text: cleanTranscript }],
      }, "operator");
      saved = result.status === 200 || result.status === 201;
    } catch {
      saved = false;
    }
  }
  response.headers.set("X-Transcript-Saved", saved ? "true" : "false");
  return response;
}

function resolveVoiceTranscribeSaveOpts(url: URL, form?: FormData): { enabled: boolean; roomId: string; callKey: string } {
  const queryEnabled = (url.searchParams.get("save_transcript") ?? "").trim().toLowerCase() === "true";
  const formEnabledRaw = form?.get("save_transcript");
  const formEnabled = typeof formEnabledRaw === "string" && formEnabledRaw.trim().toLowerCase() === "true";
  const enabled = queryEnabled || formEnabled;
  const queryRoom = (url.searchParams.get("room_id") ?? "").trim();
  const queryCallKey = (url.searchParams.get("call_key") ?? "").trim();
  const formRoom = typeof form?.get("room_id") === "string" ? String(form.get("room_id")).trim() : "";
  const formCallKey = typeof form?.get("call_key") === "string" ? String(form.get("call_key")).trim() : "";
  if ((queryRoom && formRoom && queryRoom !== formRoom) || (queryCallKey && formCallKey && queryCallKey !== formCallKey) || (queryEnabled && formEnabledRaw !== null && !formEnabled)) {
    throw new RequestValidationError("conflicting transcript save parameters");
  }
  const roomId = queryRoom || formRoom;
  const callKey = queryCallKey || formCallKey;
  if (enabled && (!roomId || !callKey)) {
    throw new RequestValidationError("save_transcript=true requires room_id and a stable call_key");
  }
  if ((roomId || callKey) && !enabled) {
    throw new RequestValidationError("room_id/call_key require save_transcript=true");
  }
  return { enabled, roomId, callKey };
}

const COHERE_NATIVE_AUDIO_FORMATS = new Set(["wav", "mp3", "mpeg", "mpga", "ogg", "flac"]);
const FFMPEG_FALLBACK_PATHS = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"];

function resolveFfmpegBinary(): string | null {
  const found = Bun.which("ffmpeg");
  if (found) return found;
  for (const candidate of FFMPEG_FALLBACK_PATHS) {
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

/** 16 kHz mono 16-bit WAV, or null when ffmpeg is missing or can't read the recording. */
async function convertToWav(audioBytes: Uint8Array, filename: string): Promise<Uint8Array | null> {
  const ffmpeg = resolveFfmpegBinary();
  if (!ffmpeg) return null;
  const ext = (filename.includes(".") ? filename.split(".").pop() ?? "" : "").toLowerCase();
  const workDir = mkdtempSync(join(tmpdir(), "peers-stt-"));
  try {
    const inPath = join(workDir, `input.${/^[a-z0-9]{1,8}$/.test(ext) ? ext : "bin"}`);
    const outPath = join(workDir, "output.wav");
    writeFileSync(inPath, audioBytes);
    const proc = Bun.spawn(
      [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", inPath, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", outPath],
      { stdin: "ignore", stdout: "ignore", stderr: "ignore", timeout: 15_000, killSignal: "SIGKILL", env: scrubVaultEnv(process.env) },
    );
    const exitCode = await proc.exited;
    if (exitCode !== 0) return null;
    const wavBytes = new Uint8Array(readFileSync(outPath));
    return wavBytes.byteLength <= 44 ? null : wavBytes;
  } catch {
    return null;
  } finally {
    rmSync(workDir, { recursive: true, force: true });
  }
}

async function prepareAudioForCohere(
  audioBytes: Uint8Array,
  mimeType: string,
  filename: string,
): Promise<{ bytes: Uint8Array; mimeType: string; filename: string } | null> {
  const mimeSubtype = (mimeType.split("/")[1] ?? "").toLowerCase().replace(/^x-/, "");
  const ext = (filename.includes(".") ? filename.split(".").pop() ?? "" : "").toLowerCase();
  if (COHERE_NATIVE_AUDIO_FORMATS.has(mimeSubtype) || COHERE_NATIVE_AUDIO_FORMATS.has(ext)) {
    return { bytes: audioBytes, mimeType, filename };
  }
  const wavBytes = await convertToWav(audioBytes, filename);
  return wavBytes && { bytes: wavBytes, mimeType: "audio/wav", filename: "voice.wav" };
}

async function handleVoiceTranscribe(req: Request, url: URL) {
  const cfg = getVoiceSttConfig();
  if (!cfg.directSttEnabled) {
    if (cfg.directProvider === "tinyasr") {
      return Response.json(
        { ok: false, error: "tinyasr_not_ready", message: tinyAsr.status(cfg.language).detail },
        { status: 503 },
      );
    }
    return Response.json(
      {
        ok: false,
        error: "direct_stt_not_configured",
        message: "클라우드 STT API 키(Deepgram / ElevenLabs / OpenAI / Groq / Cohere)가 설정되지 않았습니다.",
      },
      { status: 503 },
    );
  }

  let audioBytes: Uint8Array;
  let mimeType = "audio/mp4";
  let filename = "voice.m4a";
  let reqLang = (url.searchParams.get("language") ?? "").trim().slice(0, 16);
  let saveOpts = resolveVoiceTranscribeSaveOpts(url);

  const ct = (req.headers.get("content-type") ?? "").toLowerCase();
  if (ct.includes("multipart/form-data")) {
    const form = await req.formData();
    saveOpts = resolveVoiceTranscribeSaveOpts(url, form);
    const fileEntry = form.get("audio") ?? form.get("file");
    if (!(fileEntry instanceof Blob)) {
      throw new RequestValidationError("audio 파일이 필요합니다.");
    }
    const formLang = form.get("language");
    if (typeof formLang === "string" && formLang.trim()) {
      reqLang = formLang.trim().slice(0, 16);
    }
    if (fileEntry.size > MAX_VOICE_AUDIO_BYTES) {
      return Response.json({ ok: false, error: "audio_too_large", message: "음성 파일은 최대 15MB까지 지원합니다." }, { status: 413 });
    }
    audioBytes = new Uint8Array(await fileEntry.arrayBuffer());
    mimeType = (fileEntry.type || "audio/mp4").split(";")[0].trim() || "audio/mp4";
    if ("name" in fileEntry && typeof (fileEntry as File).name === "string" && (fileEntry as File).name.trim()) {
      filename = (fileEntry as File).name.trim();
    }
  } else {
    const buf = new Uint8Array(await req.arrayBuffer());
    if (buf.byteLength > MAX_VOICE_AUDIO_BYTES) {
      return Response.json({ ok: false, error: "audio_too_large", message: "음성 파일은 최대 15MB까지 지원합니다." }, { status: 413 });
    }
    audioBytes = buf;
    if (ct && !ct.includes("application/octet-stream")) {
      mimeType = ct.split(";")[0].trim();
    }
    if (mimeType.includes("webm")) filename = "voice.webm";
    else if (mimeType.includes("ogg")) filename = "voice.ogg";
    else if (mimeType.includes("wav")) filename = "voice.wav";
    else if (mimeType.includes("mpeg") || mimeType.includes("mp3")) filename = "voice.mp3";
  }

  if (audioBytes.byteLength < 64) {
    return Response.json({ ok: false, error: "empty_audio", message: "녹음된 음성이 너무 짧습니다. 다시 말씀해 주세요." }, { status: 400 });
  }

  const provider = cfg.directProvider;
  const language = reqLang || cfg.language || "ko";
  const rawModel = cfg.directModel || defaultDirectSttModel(provider);
  const base = (cfg.directBaseUrl || defaultDirectSttBaseUrl(provider)).replace(/\/+$/, "");
  const startedAt = Date.now();

  if (provider === "tinyasr") {
    const wavBytes = await convertToWav(audioBytes, filename);
    if (!wavBytes) {
      return Response.json(
        {
          ok: false,
          error: "unsupported_audio_format",
          message: "녹음을 읽지 못했습니다. TinyASR을 쓰려면 허브 컴퓨터에 ffmpeg가 있어야 합니다.",
        },
        { status: 400 },
      );
    }
    const result = await tinyAsr.transcribe(wavBytes, language);
    if (!result.ok) {
      return Response.json({ ok: false, error: result.error, message: result.message }, { status: result.status });
    }
    return voiceTranscribeJsonResponse({
      ok: true,
      text: result.text,
      provider,
      model: rawModel,
      language: result.language,
      latency_ms: Math.max(1, Date.now() - startedAt),
    }, result.text, saveOpts);
  }

  try {
    if (provider === "deepgram") {
      const dgModel = rawModel.replace(/^deepgram\//i, "").trim() || "nova-3";
      const params = new URLSearchParams({
        model: dgModel,
        smart_format: "true",
        punctuate: "true",
      });
      if (language && language !== "auto") {
        params.set("language", language);
      }
      const res = await fetch(`${base}/v1/listen?${params.toString()}`, {
        method: "POST",
        headers: {
          "Authorization": `Token ${cfg.directApiKey}`,
          "Content-Type": mimeType,
        },
        body: audioBytes,
        signal: AbortSignal.timeout(25_000),
      });
      if (!res.ok) {
        const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
        return Response.json(
          { ok: false, error: "stt_upstream_error", message: `Deepgram 전사 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
          { status: 502 },
        );
      }
      const data = await res.json() as Record<string, any>;
      const transcript = String(
        data?.results?.channels?.[0]?.alternatives?.[0]?.transcript ?? "",
      ).trim();
      return voiceTranscribeJsonResponse({
        ok: true,
        text: transcript,
        provider,
        model: dgModel,
        language,
        latency_ms: Math.max(1, Date.now() - startedAt),
      }, transcript, saveOpts);
    }

    if (provider === "elevenlabs") {
      let elModel = rawModel.replace(/^elevenlabs\//i, "").trim() || "scribe_v2";
      // Direct REST /v1/speech-to-text uses scribe_v2 / scribe_v1 (scribe_v2_realtime is WS-only).
      if (elModel === "scribe_v2_realtime") elModel = "scribe_v2";
      const upstreamForm = new FormData();
      upstreamForm.append("file", new Blob([audioBytes], { type: mimeType }), filename);
      upstreamForm.append("model_id", elModel);
      if (language && language !== "multi" && language !== "auto") {
        upstreamForm.append("language_code", language);
      }
      const res = await fetch(`${base}/v1/speech-to-text`, {
        method: "POST",
        headers: {
          "xi-api-key": cfg.directApiKey,
        },
        body: upstreamForm,
        signal: AbortSignal.timeout(25_000),
      });
      if (!res.ok) {
        const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
        return Response.json(
          { ok: false, error: "stt_upstream_error", message: `ElevenLabs 전사 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
          { status: 502 },
        );
      }
      const data = await res.json() as Record<string, unknown>;
      const transcript = typeof data?.text === "string" ? data.text.trim() : "";
      return voiceTranscribeJsonResponse({
        ok: true,
        text: transcript,
        provider,
        model: elModel,
        language,
        latency_ms: Math.max(1, Date.now() - startedAt),
      }, transcript, saveOpts);
    }

    if (provider === "cohere") {
      const prepared = await prepareAudioForCohere(audioBytes, mimeType, filename);
      if (!prepared) {
        return Response.json(
          {
            ok: false,
            error: "unsupported_audio_format",
            message: "Cohere STT 오디오 변환(WAV)에 실패했습니다. wav/ogg/mp3/flac 형식을 사용하거나 서버 ffmpeg 상태를 확인해 주세요.",
          },
          { status: 400 },
        );
      }
      const cohereModel = rawModel.replace(/^cohere\//i, "").trim() || "cohere-transcribe-2.0";
      const cohereLang = (!language || language === "multi") ? "auto" : language;
      const upstreamForm = new FormData();
      upstreamForm.append("file", new Blob([prepared.bytes], { type: prepared.mimeType }), prepared.filename);
      upstreamForm.append("model", cohereModel);
      upstreamForm.append("language", cohereLang);
      const res = await fetch(`${base}/v2/audio/transcriptions`, {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${cfg.directApiKey}`,
        },
        body: upstreamForm,
        signal: AbortSignal.timeout(25_000),
      });
      if (!res.ok) {
        const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
        return Response.json(
          { ok: false, error: "stt_upstream_error", message: `Cohere 전사 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
          { status: 502 },
        );
      }
      const data = await res.json() as Record<string, unknown>;
      const transcript = typeof data?.text === "string" ? data.text.trim() : "";
      return voiceTranscribeJsonResponse({
        ok: true,
        text: transcript,
        provider,
        model: cohereModel,
        language: cohereLang,
        latency_ms: Math.max(1, Date.now() - startedAt),
      }, transcript, saveOpts);
    }

    // OpenAI & Groq share the standard OpenAI /v1/audio/transcriptions multipart contract
    const upstreamForm = new FormData();
    upstreamForm.append("file", new Blob([audioBytes], { type: mimeType }), filename);
    upstreamForm.append("model", rawModel);
    if (language && language !== "multi" && language !== "auto") {
      upstreamForm.append("language", language);
    }
    const res = await fetch(`${base}/v1/audio/transcriptions`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${cfg.directApiKey}`,
      },
      body: upstreamForm,
      signal: AbortSignal.timeout(25_000),
    });
    if (!res.ok) {
      const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
      const label = provider === "groq" ? "Groq" : "OpenAI";
      return Response.json(
        { ok: false, error: "stt_upstream_error", message: `${label} 전사 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
        { status: 502 },
      );
    }
    const data = await res.json() as Record<string, unknown>;
    const transcript = typeof data?.text === "string" ? data.text.trim() : "";
    return voiceTranscribeJsonResponse({
      ok: true,
      text: transcript,
      provider,
      model: rawModel,
      language,
      latency_ms: Math.max(1, Date.now() - startedAt),
    }, transcript, saveOpts);
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return Response.json(
      { ok: false, error: "stt_network_error", message: `음성 전사 서버 통신 실패: ${msg}` },
      { status: 502 },
    );
  }
}

async function handleVoiceTts(body: Record<string, unknown>) {
  const cfg = getVoiceSttConfig();
  if (!cfg.ttsEnabled || cfg.ttsProvider === "device") {
    return Response.json(
      {
        ok: false,
        error: "cloud_tts_not_configured",
        message: "클라우드 TTS가 설정되지 않았습니다 (OpenAI / ElevenLabs / Google / Deepgram).",
      },
      { status: 503 },
    );
  }
  const rawText = typeof body.text === "string" ? body.text : "";
  const clean = rawText.replace(/```[\s\S]*?```/g, " ").replace(/\s+/g, " ").trim().slice(0, 1500);
  if (!clean) {
    throw new RequestValidationError("읽을 텍스트가 비어 있습니다.");
  }

  const reqPeerId = typeof body.peer_id === "string" ? body.peer_id.trim() : "";
  if (isHubBotTargetAddress(reqPeerId)) {
    touchHubBotVoiceCallTtl();
  }
  const peerRow = reqPeerId
    ? (db.query("SELECT id, voice_id, voice_label, voice_provider FROM peers WHERE id = ?").get(reqPeerId) as {
        id: string; voice_id?: string | null; voice_label?: string | null; voice_provider?: string | null;
      } | null)
    : null;
  const resolvedPeerVoice = peerRow ? resolvePeerVoice(peerRow, cfg) : null;

  const provider = cfg.ttsProvider;
  const base = (cfg.ttsBaseUrl || defaultTtsBaseUrl(provider)).replace(/\/+$/, "");
  const model = cfg.ttsModel || defaultTtsModel(provider);
  const explicitVoice = typeof body.voice === "string" && body.voice.trim() ? body.voice.trim().slice(0, 128) : "";
  const voice = explicitVoice || resolvedPeerVoice?.voice_id || cfg.ttsVoice || defaultTtsVoice(provider);
  const wantPcm = typeof body.format === "string" && body.format.trim().toLowerCase() === "pcm";
  const wantStream = body.stream === true || wantPcm;
  const reqLang = typeof body.language === "string" && body.language.trim()
    ? body.language.trim()
    : (/[가-힣]/.test(clean) ? "ko-KR" : "en-US");

  try {
    if (provider === "openai") {
      const res = await fetch(`${base}/v1/audio/speech`, {
        method: "POST",
        headers: {
          "Authorization": `Bearer ${cfg.ttsApiKey}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          model,
          voice,
          input: clean,
          response_format: wantPcm ? "pcm" : "mp3",
        }),
        signal: AbortSignal.timeout(25_000),
      });
      if (!res.ok) {
        const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
        return Response.json(
          { ok: false, error: "tts_upstream_error", message: `OpenAI TTS 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
          { status: 502 },
        );
      }
      const audioBody = wantStream && res.body ? res.body : await res.arrayBuffer();
      return new Response(audioBody, {
        status: 200,
        headers: {
          "Content-Type": wantPcm ? "audio/pcm; rate=24000; channels=1" : "audio/mpeg",
          "Cache-Control": "no-store",
          "X-TTS-Provider": provider,
          "X-TTS-Voice": voice,
          ...(wantPcm ? { "X-PCM-Sample-Rate": "24000", "X-PCM-Channels": "1" } : {}),
          ...(wantStream ? { "X-TTS-Streaming": "1" } : {}),
        },
      });
    }

    if (provider === "elevenlabs") {
      const elUrl = wantPcm
        ? `${base}/v1/text-to-speech/${encodeURIComponent(voice)}/stream?output_format=pcm_24000&optimize_streaming_latency=3`
        : (wantStream
          ? `${base}/v1/text-to-speech/${encodeURIComponent(voice)}/stream?optimize_streaming_latency=3`
          : `${base}/v1/text-to-speech/${encodeURIComponent(voice)}`);
      const res = await fetch(elUrl, {
        method: "POST",
        headers: {
          "xi-api-key": cfg.ttsApiKey,
          "Content-Type": "application/json",
          "Accept": wantPcm ? "application/octet-stream" : "audio/mpeg",
        },
        body: JSON.stringify({
          text: clean,
          model_id: model,
        }),
        signal: AbortSignal.timeout(25_000),
      });
      if (!res.ok) {
        const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
        return Response.json(
          { ok: false, error: "tts_upstream_error", message: `ElevenLabs TTS 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
          { status: 502 },
        );
      }
      const audioBody = wantStream && res.body ? res.body : await res.arrayBuffer();
      return new Response(audioBody, {
        status: 200,
        headers: {
          "Content-Type": wantPcm ? "audio/pcm; rate=24000; channels=1" : "audio/mpeg",
          "Cache-Control": "no-store",
          "X-TTS-Provider": provider,
          "X-TTS-Voice": voice,
          ...(wantPcm ? { "X-PCM-Sample-Rate": "24000", "X-PCM-Channels": "1" } : {}),
          ...(wantStream ? { "X-TTS-Streaming": "1" } : {}),
        },
      });
    }

    if (provider === "google") {
      const langCode = /^[a-z]{2}-[A-Z]{2}$/.test(voice.slice(0, 5))
        ? voice.slice(0, 5)
        : (reqLang.includes("-") ? reqLang : (reqLang.startsWith("en") ? "en-US" : "ko-KR"));
      const res = await fetch(`${base}/v1/text:synthesize?key=${encodeURIComponent(cfg.ttsApiKey)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          input: { text: clean },
          voice: { languageCode: langCode, name: voice },
          audioConfig: wantPcm
            ? { audioEncoding: "LINEAR16", sampleRateHertz: 24000 }
            : { audioEncoding: "MP3" },
        }),
        signal: AbortSignal.timeout(25_000),
      });
      if (!res.ok) {
        const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
        return Response.json(
          { ok: false, error: "tts_upstream_error", message: `Google Cloud TTS 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
          { status: 502 },
        );
      }
      const data = await res.json() as Record<string, unknown>;
      const b64 = typeof data?.audioContent === "string" ? data.audioContent : "";
      if (!b64) {
        return Response.json({ ok: false, error: "tts_empty_audio", message: "Google TTS 응답에 오디오가 없습니다." }, { status: 502 });
      }
      let audio = Buffer.from(b64, "base64");
      if (wantPcm && audio.length > 44 && audio.subarray(0, 4).toString("ascii") === "RIFF") {
        audio = audio.subarray(44);
      }
      return new Response(audio, {
        status: 200,
        headers: {
          "Content-Type": wantPcm ? "audio/pcm; rate=24000; channels=1" : "audio/mpeg",
          "Cache-Control": "no-store",
          "X-TTS-Provider": provider,
          "X-TTS-Voice": voice,
          ...(wantPcm ? { "X-PCM-Sample-Rate": "24000", "X-PCM-Channels": "1" } : {}),
        },
      });
    }

    // Deepgram Aura TTS
    const dgVoice = (voice || model || "aura-2-thalia-en").trim();
    const dgUrl = wantPcm
      ? `${base}/v1/speak?model=${encodeURIComponent(dgVoice)}&encoding=linear16&sample_rate=24000&container=none`
      : `${base}/v1/speak?model=${encodeURIComponent(dgVoice)}`;
    const res = await fetch(dgUrl, {
      method: "POST",
      headers: {
        "Authorization": `Token ${cfg.ttsApiKey}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ text: clean }),
      signal: AbortSignal.timeout(25_000),
    });
    if (!res.ok) {
      const errTxt = (await res.text().catch(() => "")).trim().slice(0, 200);
      return Response.json(
        { ok: false, error: "tts_upstream_error", message: `Deepgram Aura TTS 오류 (HTTP ${res.status}${errTxt ? `: ${errTxt}` : ""})` },
        { status: 502 },
      );
    }
    const audio = await res.arrayBuffer();
    return new Response(audio, {
      status: 200,
      headers: {
        "Content-Type": wantPcm ? "audio/pcm; rate=24000; channels=1" : "audio/mpeg",
        "Cache-Control": "no-store",
        "X-TTS-Provider": provider,
        "X-TTS-Voice": dgVoice,
        ...(wantPcm ? { "X-PCM-Sample-Rate": "24000", "X-PCM-Channels": "1" } : {}),
      },
    });
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return Response.json(
      { ok: false, error: "tts_network_error", message: `TTS 서버 통신 실패: ${msg}` },
      { status: 502 },
    );
  }
}

async function testVoiceTtsConfig(body: Record<string, unknown>) {
  const saved = getVoiceSttConfig();
  const rawProv = typeof body.tts_provider === "string" ? body.tts_provider.trim().toLowerCase() : "";
  if (rawProv === "device") {
    return Response.json({
      ok: true,
      server_auth_ok: true,
      worker_online: true,
      provider: "device",
      latency_ms: 1,
      model: "device",
      voice: "system",
      detail: "디바이스 기본 내장 TTS는 API 키 없이 바로 사용 가능합니다.",
    });
  }
  const provider = normalizeCloudTtsProvider(rawProv)
    ?? (saved.ttsProvider !== "device" ? saved.ttsProvider : null);
  if (!provider) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: true,
      provider: "device",
      latency_ms: 0,
      model: "",
      voice: "",
      detail: "TTS 제공자(OpenAI / ElevenLabs / Google / Deepgram)를 선택해 주세요.",
    });
  }

  const inputTtsKey = typeof body.tts_api_key === "string" ? body.tts_api_key.trim() : "";
  const inputDirectKey = typeof body.direct_api_key === "string" ? body.direct_api_key.trim() : "";
  const inputSttProv = normalizeDirectProvider(body.provider);
  let apiKey = inputTtsKey;
  if (!apiKey && saved.ttsProvider === provider && saved.ttsApiKey) {
    apiKey = saved.ttsApiKey;
  }
  if (!apiKey && (provider === "openai" || provider === "elevenlabs" || provider === "deepgram")) {
    if (inputDirectKey && (inputSttProv === provider || (!inputSttProv && saved.directProvider === provider))) {
      apiKey = inputDirectKey;
    } else if (saved.directProvider === provider && saved.directApiKey) {
      apiKey = saved.directApiKey;
    } else {
      apiKey = keptDirectKey(provider);
    }
  }

  const label = provider === "openai"
    ? "OpenAI TTS"
    : provider === "elevenlabs"
      ? "ElevenLabs"
      : provider === "google"
        ? "Google Cloud TTS"
        : "Deepgram Aura";
  const model = typeof body.tts_model === "string" && body.tts_model.trim()
    ? body.tts_model.trim()
    : (saved.ttsProvider === provider && saved.ttsModel ? saved.ttsModel : defaultTtsModel(provider));
  const voice = typeof body.tts_voice === "string" && body.tts_voice.trim()
    ? body.tts_voice.trim()
    : (saved.ttsProvider === provider && saved.ttsVoice ? saved.ttsVoice : defaultTtsVoice(provider));

  if (!apiKey) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: true,
      provider,
      latency_ms: 0,
      model,
      voice,
      detail: `${label} API Key를 입력해 주세요.`,
    });
  }

  const base = (
    (typeof body.tts_base_url === "string" && body.tts_base_url.trim())
      ? body.tts_base_url.trim().replace(/\/+$/, "")
      : (saved.ttsProvider === provider && saved.ttsBaseUrl ? saved.ttsBaseUrl : defaultTtsBaseUrl(provider))
  ).replace(/\/+$/, "");

  let probeUrl = "";
  const headers: Record<string, string> = { "Accept": "application/json" };
  if (provider === "openai") {
    probeUrl = `${base}/v1/models`;
    headers["Authorization"] = `Bearer ${apiKey}`;
  } else if (provider === "elevenlabs") {
    probeUrl = `${base}/v1/user`;
    headers["xi-api-key"] = apiKey;
  } else if (provider === "google") {
    probeUrl = `${base}/v1/voices?key=${encodeURIComponent(apiKey)}`;
  } else {
    probeUrl = `${base}/v1/projects`;
    headers["Authorization"] = `Token ${apiKey}`;
  }

  const startedAt = Date.now();
  let ok = false;
  let errorDetail = "";
  try {
    const res = await fetch(probeUrl, {
      method: "GET",
      headers,
      signal: AbortSignal.timeout(6000),
    });
    if (res.ok) {
      ok = true;
    } else if (res.status === 401 || res.status === 403) {
      errorDetail = `${label} API Key가 올바르지 않습니다 (HTTP ${res.status}).`;
    } else {
      const txt = (await res.text().catch(() => "")).trim().slice(0, 140);
      errorDetail = `${label} 서버 응답 오류 (HTTP ${res.status}${txt ? `: ${txt}` : ""})`;
    }
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    errorDetail = `${label} 서버에 연결할 수 없습니다: ${msg}`;
  }
  const latencyMs = Math.max(1, Date.now() - startedAt);

  if (!ok) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: true,
      provider,
      latency_ms: latencyMs,
      model,
      voice,
      detail: errorDetail,
    });
  }

  return Response.json({
    ok: true,
    server_auth_ok: true,
    worker_online: true,
    provider,
    latency_ms: latencyMs,
    model,
    voice,
    detail: `${label} API 키 인증 성공 (${latencyMs}ms) — 음성 읽기(${voice}) 바로 사용 가능합니다!`,
  });
}

async function testLiveKitSttConfig(body: Record<string, unknown>) {
  const saved = getVoiceSttConfig();
  const requestedDirect = normalizeDirectProvider(body.provider);
  const rawProvider = typeof body.provider === "string" ? body.provider.trim().toLowerCase() : "";
  if (rawProvider === "device") {
    // Device STT needs no credentials: report readiness without probing anything.
    return Response.json({
      ok: true,
      server_auth_ok: true,
      worker_online: true,
      provider: "device",
      latency_ms: 0,
      agent_name: "device",
      model: "",
      detail: "디바이스 내장 STT는 API 키 없이 바로 사용할 수 있습니다.",
    });
  }
  const hasDirectKeyInput = typeof body.direct_api_key === "string" && body.direct_api_key.trim().length > 0;
  const shouldTestDirect =
    requestedDirect !== null
    || (rawProvider !== "livekit" && (hasDirectKeyInput || saved.provider === "deepgram" || saved.provider === "elevenlabs" || saved.provider === "openai" || saved.provider === "groq" || saved.provider === "cohere" || saved.provider === "tinyasr"));

  if (shouldTestDirect) {
    const provider: DirectSttProvider = requestedDirect ?? saved.directProvider;
    if (provider === "tinyasr") {
      const startedAt = Date.now();
      const checked = await tinyAsr.check(typeof body.language === "string" && body.language.trim() ? body.language : saved.language);
      return Response.json({
        ok: checked.ok,
        server_auth_ok: checked.ok,
        worker_online: true,
        provider,
        latency_ms: checked.ok ? Math.max(1, Date.now() - startedAt) : 0,
        agent_name: "direct",
        model: defaultDirectSttModel(provider),
        detail: checked.detail,
      });
    }
    const inputTtsKey = typeof body.tts_api_key === "string" ? body.tts_api_key.trim() : "";
    let apiKey = hasDirectKeyInput
      ? String(body.direct_api_key).trim()
      : (provider === saved.directProvider ? saved.directApiKey : keptDirectKey(provider));
    if (!apiKey && provider === "elevenlabs") {
      apiKey = inputTtsKey || resolveElevenLabsApiKey(saved);
    } else if (!apiKey && (provider === "openai" || provider === "deepgram")) {
      if (inputTtsKey) apiKey = inputTtsKey;
      else if (saved.ttsProvider === provider && saved.ttsApiKey) apiKey = saved.ttsApiKey;
    }
    const model = typeof body.direct_model === "string" && body.direct_model.trim()
      ? body.direct_model.trim()
      : (requestedDirect && requestedDirect !== saved.directProvider
        ? defaultDirectSttModel(requestedDirect)
        : saved.directModel);
    const baseUrl = typeof body.direct_base_url === "string" && body.direct_base_url.trim()
      ? body.direct_base_url.trim().replace(/\/+$/, "")
      : saved.directBaseUrl;
    return await testDirectSttConfig(provider, apiKey, model, baseUrl);
  }

  const rawUrl = typeof body.url === "string" && body.url.trim()
    ? body.url.trim().replace(/\/+$/, "")
    : saved.url;
  const apiKey = typeof body.api_key === "string" && body.api_key.trim()
    ? body.api_key.trim()
    : saved.apiKey;
  const apiSecret = typeof body.api_secret === "string" && body.api_secret.trim()
    ? body.api_secret.trim()
    : saved.apiSecret;
  const model = typeof body.model === "string" && body.model.trim()
    ? body.model.trim()
    : saved.model;
  const agentName = typeof body.agent_name === "string" && body.agent_name.trim()
    ? body.agent_name.trim()
    : saved.agentName;

  if (!rawUrl || !apiKey || !apiSecret) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: isVoiceWorkerOnline(agentName),
      latency_ms: 0,
      agent_name: agentName,
      model,
      detail: "LiveKit URL, API Key, API Secret을 모두 입력해 주세요.",
    });
  }
  if (!/^wss?:\/\/[^\s/$.?#].[^\s]*$/i.test(rawUrl)) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: isVoiceWorkerOnline(agentName),
      latency_ms: 0,
      agent_name: agentName,
      model,
      detail: "LiveKit URL은 wss:// 또는 ws:// 로 시작해야 합니다.",
    });
  }

  const httpBase = rawUrl.replace(/^wss:\/\//i, "https://").replace(/^ws:\/\//i, "http://");
  const nowSec = Math.floor(Date.now() / 1000);
  const jwt = signLiveKitJwt(apiKey, apiSecret, {
    nbf: nowSec - 5,
    exp: nowSec + 60,
    video: { roomList: true },
  });

  const startedAt = Date.now();
  let serverAuthOk = false;
  let authError = "";
  try {
    const res = await fetch(`${httpBase}/twirp/livekit.RoomService/ListRooms`, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${jwt}`,
        "Content-Type": "application/json",
      },
      body: "{}",
      signal: AbortSignal.timeout(6000),
    });
    if (res.ok) {
      serverAuthOk = true;
    } else if (res.status === 401 || res.status === 403) {
      authError = `API Key 또는 API Secret이 올바르지 않습니다 (HTTP ${res.status}).`;
    } else {
      const txt = (await res.text().catch(() => "")).trim().slice(0, 140);
      authError = `LiveKit 서버 응답 오류 (HTTP ${res.status}${txt ? `: ${txt}` : ""})`;
    }
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    authError = `LiveKit 서버에 연결할 수 없습니다: ${msg}`;
  }
  const latencyMs = Math.max(1, Date.now() - startedAt);
  const workerOnline = isVoiceWorkerOnline(agentName);

  if (!serverAuthOk) {
    return Response.json({
      ok: false,
      server_auth_ok: false,
      worker_online: workerOnline,
      latency_ms: latencyMs,
      agent_name: agentName,
      model,
      detail: authError,
    });
  }

  if (!workerOnline) {
    return Response.json({
      ok: false,
      server_auth_ok: true,
      worker_online: false,
      latency_ms: latencyMs,
      agent_name: agentName,
      model,
      detail: `LiveKit 키 인증은 성공(${latencyMs}ms)했지만, STT 워커(${agentName})가 실행 중이 아닙니다. 서버에서 livekit-stt-worker를 켜거나 '디바이스 기본' STT를 사용해 주세요.`,
    });
  }

  const needsElevenKey = /^(?:elevenlabs\/|scribe_)/i.test(model);
  if (needsElevenKey) {
    const inputElKey =
      (typeof body.tts_api_key === "string" ? body.tts_api_key.trim() : "")
      || (typeof body.direct_api_key === "string" ? body.direct_api_key.trim() : "")
      || resolveElevenLabsApiKey(saved);
    if (!inputElKey) {
      return Response.json({
        ok: false,
        server_auth_ok: true,
        worker_online: true,
        latency_ms: latencyMs,
        agent_name: agentName,
        model,
        detail: `LiveKit 연결은 정상(${latencyMs}ms)이지만, ${model} 모델은 ElevenLabs API Key가 필요합니다. 위 TTS 또는 STT 설정에 ElevenLabs API Key를 입력해 주세요.`,
      });
    }
  }

  return Response.json({
    ok: true,
    server_auth_ok: true,
    worker_online: true,
    latency_ms: latencyMs,
    agent_name: agentName,
    model,
    detail: `LiveKit 서버 인증 성공 (${latencyMs}ms) · STT 워커(${agentName}) 온라인 (${model}) — 바로 사용 가능합니다!`,
  });
}

  return {
    getVoiceSttConfig,
    publicVoiceSttConfig,
    saveVoiceSttConfig,
    clearVoiceSttConfig,
    syncVoiceEnvFile,
    handleListVoiceCatalog,
    mintLiveKitCallToken,
    mintLiveKitSttToken,
    testDirectSttConfig,
    testLiveKitSttConfig,
    testVoiceTtsConfig,
    handleVoiceTts,
    handleVoiceTranscribe,
    handlePostVoiceTranscript,
    handleListVoiceTranscripts,
    handleGetVoiceTranscript,
    handleDecideVoiceProposal,
    saveVoiceTranscriptPayload,
    voiceOwnerScope,
    resolvePeerVoice,
    normalizeCloudTtsProvider,
    recordVoiceWorkerHeartbeat,
  };
}

