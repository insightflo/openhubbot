// Telegram Bot API bridge for HubBot (broker/telegram.ts).
//
// Clean-room implementation of the small official Telegram Bot API surface
// HubBot needs: long-polling `getUpdates` for inbound messages, `sendMessage`
// for outbound mirroring, and `getMe` for connection tests. Everything goes
// through the plain Bot HTTP API (https://api.telegram.org/bot<TOKEN>/<method>)
// using standard fetch, so no third-party SDK or copied code is involved.
//
// Security model (fail-closed, docs/gates/architecture-gate.md):
// - Inbound messages are accepted ONLY from chats explicitly allowlisted in
//   the stored config. Unapproved chats are recorded in the `last_seen_*`
//   fields (so an operator can approve them in settings) and never reach
//   HubBot. While the allowlist is empty the bot answers with one polite
//   refusal instead of silently dropping the human.
// - `bot_token` lives in `hub_settings["hubbot_telegram_config"]` and is never
//   echoed back: `getPublicConfig()` exposes only `has_bot_token` plus a
//   masked `token_hint`.
// - `last_update_id` is persisted BEFORE inbound delivery, so a broker crash
//   never replays an already confirmed update (at-most-once delivery).
//
// Runtime dependencies (settings store, secret masking, inbound hook) are
// injected via `TelegramModuleDeps`, following the same DI pattern as
// broker/telephony.ts and broker/inspector.ts, so this module never imports
// the broker or the database directly. `apiBaseUrl` and `fetchImpl` stay
// injectable so tests can run against an offline loopback fake.

// --- Constants ---------------------------------------------------------------

/** `hub_settings` key holding the persisted Telegram broker config. */
export const TELEGRAM_SETTINGS_KEY = "hubbot_telegram_config";
/** Default official Telegram Bot API base (injectable for tests). */
export const TELEGRAM_API_BASE_DEFAULT = "https://api.telegram.org";
/** Long-poll hold time the production loop asks Telegram for. */
export const TELEGRAM_LONG_POLL_TIMEOUT_SECONDS = 20;
/** Small pause between successful polls (keeps idle loops gentle). */
export const TELEGRAM_POLL_INTERVAL_MS = 250;
/** First backoff delay after a network/429 failure. */
export const TELEGRAM_INITIAL_BACKOFF_MS = 1000;
/** Hard cap for exponential backoff. */
export const TELEGRAM_MAX_BACKOFF_MS = 30000;
/** Telegram rejects messages over 4096 chars; 4000 keeps a safe margin. */
export const TELEGRAM_MAX_MESSAGE_CHARS = 4000;
/** Max characters accepted for a single chat id entry. */
export const TELEGRAM_MAX_CHAT_ID_CHARS = 64;
/** Max allowlisted chats stored in one config. */
export const TELEGRAM_MAX_ALLOWED_CHATS = 100;
/** Max characters accepted for a bot token. */
export const TELEGRAM_MAX_BOT_TOKEN_CHARS = 256;

// --- Types -------------------------------------------------------------------

export interface TelegramInboundEvent {
  chatId: string;
  userId: string;
  username: string;
  displayName: string;
  text: string;
  messageId: number;
}

export interface TelegramModuleDeps {
  getSetting(key: string): string | null;
  setSetting(key: string, value: string): void;
  deleteSetting(key: string): void;
  maskSecret(secret: string): string;
  onInboundMessage(evt: TelegramInboundEvent): Promise<void> | void;
  /** Override for offline loopback tests; defaults to the official API. */
  apiBaseUrl?: string;
  /** Override fetch for tests or proxies; defaults to global fetch. */
  fetchImpl?: typeof fetch;
}

export interface TelegramStoredConfig {
  enabled: boolean;
  bot_token: string;
  allowed_chat_ids: string[];
  mirror_proactive: boolean;
  last_update_id: number;
  bot_username: string;
  last_seen_chat_id: string;
  last_seen_from: string;
  last_seen_at: string;
  last_error: string;
  updated_at: string;
}

export interface TelegramPublicConfig {
  ok: true;
  enabled: boolean;
  has_bot_token: boolean;
  token_hint: string;
  allowed_chat_ids: string[];
  mirror_proactive: boolean;
  bot_username: string;
  last_seen_chat_id: string;
  last_seen_from: string;
  last_seen_at: string;
  polling_active: boolean;
  last_error: string;
}

export type TelegramConfigActionResult =
  | TelegramPublicConfig
  | { ok: false; error: string };

export type TelegramTestConnectionResult =
  | { ok: true; bot_id: number; bot_username: string; first_name: string }
  | { ok: false; error: string };

export type TelegramPollResult =
  | { ok: true; processed: number }
  | { ok: false; error: string; retryAfterMs?: number };

export interface TelegramSendResult {
  ok: boolean;
  skipped: boolean;
  sent: number;
  error?: string;
}

export interface TelegramModule {
  getPublicConfig(): TelegramPublicConfig;
  handleGetConfig(): TelegramPublicConfig;
  handlePutConfig(body: unknown): TelegramConfigActionResult;
  handleDeleteConfig(): TelegramConfigActionResult;
  handleTestConnection(body: unknown): Promise<TelegramTestConnectionResult>;
  start(): boolean;
  stop(): void;
  pollOnce(timeoutSeconds?: number): Promise<TelegramPollResult>;
  sendTextToChat(chatId: string, text: string): Promise<TelegramSendResult>;
  mirrorHubBotOutbound(text: string, preferredChatId?: string): Promise<TelegramSendResult>;
  isPollingActive(): boolean;
}

// --- Pure helpers ------------------------------------------------------------

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function clipTelegramText(value: string, maxChars: number): string {
  return value.length > maxChars ? value.slice(0, maxChars) : value;
}

function defaultTelegramMaskSecret(secret: string): string {
  if (!secret) return "";
  if (secret.length >= 10) return `${secret.slice(0, 4)}••••${secret.slice(-4)}`;
  return "••••";
}

/**
 * Rewrites `[[report:<id>|<title>]]` markers into readable
 * `[보고서 #<id>] <title>` lines so mirrored Telegram text carries no raw
 * bracket noise.
 */
export function formatTelegramOutboundText(text: string): string {
  if (!text.includes("[[report:")) return text;
  return text.replace(
    /\[\[report:([0-9]{1,9})\|([^\[\]]{0,200}?)\]\]/g,
    (_match: string, id: string, title: string) => {
      const trimmedTitle = String(title).trim();
      return trimmedTitle ? `[보고서 #${id}] ${trimmedTitle}` : `[보고서 #${id}]`;
    },
  );
}

/**
 * Splits text into Telegram-safe chunks (<= 4000 chars). Prefers newline
 * boundaries so mirrored paragraphs stay readable; a single oversized line is
 * hard-split on character boundaries as a last resort.
 */
export function chunkTelegramText(text: string): string[] {
  if (text.length <= TELEGRAM_MAX_MESSAGE_CHARS) return [text];
  const chunks: string[] = [];
  let current = "";
  const flush = (): void => {
    if (current.length > 0) {
      chunks.push(current);
      current = "";
    }
  };
  for (const line of text.split("\n")) {
    if (line.length > TELEGRAM_MAX_MESSAGE_CHARS) {
      flush();
      let rest = line;
      while (rest.length > TELEGRAM_MAX_MESSAGE_CHARS) {
        chunks.push(rest.slice(0, TELEGRAM_MAX_MESSAGE_CHARS));
        rest = rest.slice(TELEGRAM_MAX_MESSAGE_CHARS);
      }
      current = rest;
      continue;
    }
    const candidate = current.length === 0 ? line : `${current}\n${line}`;
    if (candidate.length > TELEGRAM_MAX_MESSAGE_CHARS) {
      flush();
      current = line;
    } else {
      current = candidate;
    }
  }
  flush();
  return chunks;
}

function normalizeTelegramUpdateId(value: unknown): number {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num) || num < 0) return 0;
  return Math.floor(num);
}

/**
 * Normalizes chat id lists: accepts strings or numbers, trims, drops empty or
 * oversized entries, deduplicates, and caps the list length.
 */
export function normalizeTelegramChatIds(value: unknown, maxEntries: number = TELEGRAM_MAX_ALLOWED_CHATS): string[] {
  if (!Array.isArray(value)) return [];
  const out: string[] = [];
  const seen = new Set<string>();
  for (const entry of value) {
    if (entry === null || entry === undefined) continue;
    const cleaned = String(entry).trim();
    if (!cleaned || cleaned.length > TELEGRAM_MAX_CHAT_ID_CHARS) continue;
    if (seen.has(cleaned)) continue;
    seen.add(cleaned);
    out.push(cleaned);
    if (out.length >= maxEntries) break;
  }
  return out;
}

function telegramDisplayName(from: Record<string, unknown>): string {
  const first = typeof from.first_name === "string" ? from.first_name.trim() : "";
  const last = typeof from.last_name === "string" ? from.last_name.trim() : "";
  const joined = [first, last].filter(Boolean).join(" ");
  if (joined) return clipTelegramText(joined, 120);
  const username = typeof from.username === "string" ? from.username.trim() : "";
  return clipTelegramText(username, 120);
}

function telegramSenderLabel(username: string, displayName: string, userId: string): string {
  if (username) return clipTelegramText(`@${username}`, 120);
  if (displayName) return displayName;
  return userId || "unknown";
}

function telegramSleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, ms);
  });
}

// --- Module factory ----------------------------------------------------------

export function createTelegramModule(deps: TelegramModuleDeps): TelegramModule {
  const apiBase = (deps.apiBaseUrl ?? TELEGRAM_API_BASE_DEFAULT).replace(/\/+$/, "");
  const fetcher: typeof fetch = deps.fetchImpl ?? fetch;
  const maskSecretFn: (secret: string) => string =
    typeof deps.maskSecret === "function" ? deps.maskSecret : defaultTelegramMaskSecret;

  // Polling state. The generation counter makes stop()/start() restarts race
  // free: an old loop exits as soon as its generation is superseded.
  let loopGeneration = 0;
  let pollingActive = false;
  let pollAbort: AbortController | null = null;
  let backoffMs = 0;

  // --- Config persistence ----------------------------------------------------

  function emptyTelegramConfig(): TelegramStoredConfig {
    return {
      enabled: false,
      bot_token: "",
      allowed_chat_ids: [],
      mirror_proactive: true,
      last_update_id: 0,
      bot_username: "",
      last_seen_chat_id: "",
      last_seen_from: "",
      last_seen_at: "",
      last_error: "",
      updated_at: "",
    };
  }

  function readStoredConfig(): TelegramStoredConfig {
    let raw: string | null = null;
    try {
      raw = deps.getSetting(TELEGRAM_SETTINGS_KEY);
    } catch {
      raw = null;
    }
    if (!raw) return emptyTelegramConfig();
    let parsed: unknown = null;
    try {
      parsed = JSON.parse(raw);
    } catch {
      parsed = null;
    }
    if (!isPlainObject(parsed)) return emptyTelegramConfig();
    return {
      enabled: parsed.enabled === true,
      bot_token: typeof parsed.bot_token === "string" ? parsed.bot_token.trim() : "",
      allowed_chat_ids: normalizeTelegramChatIds(parsed.allowed_chat_ids),
      mirror_proactive: parsed.mirror_proactive === undefined ? true : parsed.mirror_proactive === true,
      last_update_id: normalizeTelegramUpdateId(parsed.last_update_id),
      bot_username: typeof parsed.bot_username === "string" ? parsed.bot_username.trim() : "",
      last_seen_chat_id: typeof parsed.last_seen_chat_id === "string" ? parsed.last_seen_chat_id.trim() : "",
      last_seen_from: typeof parsed.last_seen_from === "string" ? parsed.last_seen_from.trim() : "",
      last_seen_at: typeof parsed.last_seen_at === "string" ? parsed.last_seen_at : "",
      last_error: typeof parsed.last_error === "string" ? parsed.last_error : "",
      updated_at: typeof parsed.updated_at === "string" ? parsed.updated_at : "",
    };
  }

  function writeStoredConfig(config: TelegramStoredConfig): void {
    try {
      deps.setSetting(TELEGRAM_SETTINGS_KEY, JSON.stringify(config));
    } catch {
      // Storage failures must never crash the polling loop.
    }
  }

  function recordLastError(error: string, config?: TelegramStoredConfig): void {
    const clipped = clipTelegramText(error, 300);
    try {
      if (config) {
        config.last_error = clipped;
        writeStoredConfig(config);
        return;
      }
      const fresh = readStoredConfig();
      fresh.last_error = clipped;
      writeStoredConfig(fresh);
    } catch {
      // Ignore: observability writes are best-effort.
    }
  }

  // --- Telegram HTTP client --------------------------------------------------

  /** Never lets the bot token leak into error strings or logs. */
  function sanitizeTelegramErrorText(err: unknown, token: string): string {
    let message = "network_error";
    if (err instanceof Error && err.message) message = err.message;
    else if (typeof err === "string" && err) message = err;
    if (token) message = message.split(token).join("***");
    return clipTelegramText(message, 300);
  }

  async function telegramApiCall<T = unknown>(
    method: string,
    token: string,
    body?: Record<string, unknown>,
    signal?: AbortSignal,
  ): Promise<{ ok: true; result: T } | { ok: false; error: string; retryAfterMs?: number }> {
    const url = `${apiBase}/bot${token}/${method}`;
    try {
      const response = await fetcher(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body ?? {}),
        ...(signal ? { signal } : {}),
      });
      let data: unknown = null;
      try {
        data = await response.json();
      } catch {
        data = null;
      }
      if (!isPlainObject(data)) {
        return { ok: false, error: `telegram_http_${response.status}` };
      }
      if (data.ok !== true) {
        const description = typeof data.description === "string" ? data.description : "";
        const parameters = isPlainObject(data.parameters) ? data.parameters : null;
        const retryAfter = parameters !== null && typeof parameters.retry_after === "number"
          ? Math.round(parameters.retry_after * 1000)
          : undefined;
        const label = description
          ? `telegram_error_${response.status}: ${sanitizeTelegramErrorText(description, token)}`
          : `telegram_error_${response.status}`;
        return { ok: false, error: label, ...(retryAfter !== undefined ? { retryAfterMs: retryAfter } : {}) };
      }
      return { ok: true, result: data.result as T };
    } catch (err) {
      if (signal?.aborted) return { ok: false, error: "aborted" };
      return { ok: false, error: sanitizeTelegramErrorText(err, token) };
    }
  }

  // --- Inbound processing ----------------------------------------------------

  async function sendRefusalToUnapprovedChat(token: string, chatId: string): Promise<void> {
    try {
      await telegramApiCall("sendMessage", token, {
        chat_id: chatId,
        text:
          "이 채팅은 아직 HubBot 허브에 등록되어 있지 않습니다. " +
          `관리자가 설정에서 이 채팅(chat ID: ${chatId})을 허용 목록에 추가하면 HubBot이 여기서 답변을 시작합니다.`,
      });
    } catch {
      // Refusal delivery is best-effort; it must never break polling.
    }
  }

  /**
   * Applies the fail-closed allowlist gate to one message. Returns 1 when the
   * message was delivered to `onInboundMessage`, 0 otherwise.
   */
  async function processInboundMessage(
    config: TelegramStoredConfig,
    message: Record<string, unknown>,
  ): Promise<number> {
    const chat = isPlainObject(message.chat) ? message.chat : {};
    const chatId = chat.id === null || chat.id === undefined ? "" : String(chat.id).trim();
    if (!chatId) return 0;
    const text = typeof message.text === "string" ? message.text : "";
    const from = isPlainObject(message.from) ? message.from : {};
    const userId = from.id === null || from.id === undefined ? "" : String(from.id).trim();
    const username = typeof from.username === "string" ? from.username.trim() : "";
    const displayName = telegramDisplayName(from);

    if (!config.allowed_chat_ids.includes(chatId)) {
      // Unapproved chat: record it for one-click operator approval and never
      // forward anything to HubBot. Only while the allowlist is completely
      // empty do we spend one polite refusal so the human is not ignored.
      config.last_seen_chat_id = chatId;
      config.last_seen_from = telegramSenderLabel(username, displayName, userId);
      config.last_seen_at = new Date().toISOString();
      writeStoredConfig(config);
      if (text.trim() && config.allowed_chat_ids.length === 0 && config.bot_token) {
        await sendRefusalToUnapprovedChat(config.bot_token, chatId);
      }
      return 0;
    }

    if (!text.trim()) return 0;

    const messageId = normalizeTelegramUpdateId(message.message_id);
    try {
      await deps.onInboundMessage({
        chatId,
        userId,
        username,
        displayName,
        text,
        messageId,
      });
      return 1;
    } catch (err) {
      recordLastError(`on_inbound_handler_failed: ${sanitizeTelegramErrorText(err, config.bot_token)}`, config);
      return 0;
    }
  }

  async function pollOnceCore(
    timeoutSeconds: number,
    signal?: AbortSignal,
  ): Promise<TelegramPollResult> {
    const config = readStoredConfig();
    if (!config.enabled || !config.bot_token) {
      return { ok: false, error: "not_configured" };
    }
    // Confirm everything up to last_update_id and fetch only newer updates.
    const offset = config.last_update_id + 1;
    const response = await telegramApiCall<unknown[]>(
      "getUpdates",
      config.bot_token,
      {
        offset,
        timeout: Math.max(0, Math.floor(timeoutSeconds)),
        allowed_updates: ["message"],
      },
      signal,
    );
    if (!response.ok) {
      if (!(signal?.aborted)) {
        recordLastError(response.error, config);
      }
      return {
        ok: false,
        error: response.error,
        ...(response.retryAfterMs !== undefined ? { retryAfterMs: response.retryAfterMs } : {}),
      };
    }
    const updates = Array.isArray(response.result) ? response.result : [];
    let delivered = 0;
    for (const update of updates) {
      if (!isPlainObject(update)) continue;
      const updateId = normalizeTelegramUpdateId(update.update_id);
      if (updateId <= 0) continue;
      if (updateId > config.last_update_id) {
        // Persist the offset BEFORE any delivery work: crash-safe
        // at-most-once handling (a restarted broker never replays).
        config.last_update_id = updateId;
        writeStoredConfig(config);
      }
      const message = isPlainObject(update.message) ? update.message : null;
      if (!message) continue;
      delivered += await processInboundMessage(config, message);
    }
    return { ok: true, processed: delivered };
  }

  // --- Long-polling loop -----------------------------------------------------

  async function runPollLoop(generation: number): Promise<void> {
    // Yield one microtask before the first fetch so a synchronous stop()
    // right after start() always wins the restart race without ever
    // dispatching a request.
    await Promise.resolve();
    while (generation === loopGeneration) {
      const config = readStoredConfig();
      if (!config.enabled || !config.bot_token) break;
      const controller = new AbortController();
      pollAbort = controller;
      let result: TelegramPollResult;
      try {
        result = await pollOnceCore(TELEGRAM_LONG_POLL_TIMEOUT_SECONDS, controller.signal);
      } catch {
        result = { ok: false, error: "network_error" };
      }
      if (pollAbort === controller) pollAbort = null;
      if (generation !== loopGeneration) break;
      if (result.ok) {
        backoffMs = 0;
        await telegramSleep(TELEGRAM_POLL_INTERVAL_MS);
      } else {
        // Exponential backoff on network/429 errors, capped at 30s. A
        // Telegram-provided retry_after wins when present.
        const nextBackoff = result.retryAfterMs ?? (backoffMs > 0 ? backoffMs * 2 : TELEGRAM_INITIAL_BACKOFF_MS);
        backoffMs = Math.min(Math.max(nextBackoff, TELEGRAM_INITIAL_BACKOFF_MS), TELEGRAM_MAX_BACKOFF_MS);
        await telegramSleep(backoffMs);
      }
    }
    if (generation === loopGeneration) {
      pollingActive = false;
    }
  }

  function start(): boolean {
    const config = readStoredConfig();
    if (!config.enabled || !config.bot_token) {
      pollingActive = false;
      return false;
    }
    const generation = ++loopGeneration;
    backoffMs = 0;
    pollingActive = true;
    void runPollLoop(generation);
    return true;
  }

  function stop(): void {
    loopGeneration += 1;
    pollingActive = false;
    backoffMs = 0;
    if (pollAbort) {
      pollAbort.abort();
      pollAbort = null;
    }
  }

  function restartPollingLoop(): void {
    stop();
    start();
  }

  // --- Outbound mirror -------------------------------------------------------

  async function sendTextToChat(chatId: string, text: string): Promise<TelegramSendResult> {
    const cleanedChatId = String(chatId ?? "").trim();
    if (!cleanedChatId) return { ok: false, skipped: true, sent: 0, error: "invalid_chat_id" };
    const config = readStoredConfig();
    if (!config.bot_token) return { ok: false, skipped: true, sent: 0, error: "not_configured" };
    const formatted = formatTelegramOutboundText(String(text ?? ""));
    if (!formatted.trim()) return { ok: false, skipped: true, sent: 0, error: "empty_text" };
    const chunks = chunkTelegramText(formatted);
    let sent = 0;
    let lastError = "";
    for (const chunk of chunks) {
      const response = await telegramApiCall("sendMessage", config.bot_token, {
        chat_id: cleanedChatId,
        text: chunk,
      });
      if (response.ok) {
        sent += 1;
      } else {
        lastError = response.error;
      }
    }
    if (sent < chunks.length) {
      recordLastError(`send_message_failed: ${lastError}`);
      return { ok: false, skipped: false, sent, error: lastError };
    }
    return { ok: true, skipped: false, sent };
  }

  async function mirrorHubBotOutbound(text: string, preferredChatId?: string): Promise<TelegramSendResult> {
    const config = readStoredConfig();
    if (
      !config.enabled ||
      !config.bot_token ||
      !config.mirror_proactive ||
      config.allowed_chat_ids.length === 0
    ) {
      return { ok: true, skipped: true, sent: 0 };
    }
    const cleanedPreferred = preferredChatId === undefined || preferredChatId === null
      ? ""
      : String(preferredChatId).trim();
    const targets = cleanedPreferred && config.allowed_chat_ids.includes(cleanedPreferred)
      ? [cleanedPreferred]
      : [...config.allowed_chat_ids];
    let sent = 0;
    let allOk = true;
    let lastError = "";
    for (const chatId of targets) {
      const result = await sendTextToChat(chatId, text);
      sent += result.sent;
      if (!result.ok) {
        allOk = false;
        lastError = result.error ?? "send_failed";
      }
    }
    return { ok: allOk, skipped: false, sent, ...(lastError ? { error: lastError } : {}) };
  }

  // --- Config handlers -------------------------------------------------------

  function getPublicConfig(): TelegramPublicConfig {
    const config = readStoredConfig();
    return {
      ok: true,
      enabled: config.enabled,
      has_bot_token: config.bot_token.length > 0,
      token_hint: config.bot_token ? maskSecretFn(config.bot_token) : "",
      allowed_chat_ids: [...config.allowed_chat_ids],
      mirror_proactive: config.mirror_proactive,
      bot_username: config.bot_username,
      last_seen_chat_id: config.last_seen_chat_id,
      last_seen_from: config.last_seen_from,
      last_seen_at: config.last_seen_at,
      polling_active: pollingActive,
      last_error: config.last_error,
    };
  }

  function handleGetConfig(): TelegramPublicConfig {
    return getPublicConfig();
  }

  function handlePutConfig(body: unknown): TelegramConfigActionResult {
    if (!isPlainObject(body)) {
      return { ok: false, error: "invalid_body" };
    }
    if ("enabled" in body && typeof body.enabled !== "boolean") {
      return { ok: false, error: "enabled_must_be_boolean" };
    }
    if ("mirror_proactive" in body && typeof body.mirror_proactive !== "boolean") {
      return { ok: false, error: "mirror_proactive_must_be_boolean" };
    }
    if ("clear_bot_token" in body && typeof body.clear_bot_token !== "boolean") {
      return { ok: false, error: "clear_bot_token_must_be_boolean" };
    }
    let botTokenInput: string | null = null;
    if ("bot_token" in body && body.bot_token !== undefined && body.bot_token !== null) {
      if (typeof body.bot_token !== "string") {
        return { ok: false, error: "bot_token_must_be_string" };
      }
      const cleaned = body.bot_token.trim();
      if (!cleaned) {
        return { ok: false, error: "bot_token_must_be_non_empty" };
      }
      if (cleaned.length > TELEGRAM_MAX_BOT_TOKEN_CHARS) {
        return { ok: false, error: "bot_token_too_long" };
      }
      botTokenInput = cleaned;
    }
    let allowedInput: string[] | null = null;
    if ("allowed_chat_ids" in body && body.allowed_chat_ids !== undefined && body.allowed_chat_ids !== null) {
      if (!Array.isArray(body.allowed_chat_ids)) {
        return { ok: false, error: "allowed_chat_ids_must_be_array" };
      }
      for (const entry of body.allowed_chat_ids) {
        if (entry === null || entry === undefined) continue;
        if (typeof entry !== "string" && typeof entry !== "number") {
          return { ok: false, error: "allowed_chat_ids_entries_must_be_string_or_number" };
        }
      }
      const requested = normalizeTelegramChatIds(body.allowed_chat_ids, TELEGRAM_MAX_ALLOWED_CHATS * 10);
      if (requested.length > TELEGRAM_MAX_ALLOWED_CHATS) {
        return { ok: false, error: "allowed_chat_ids_too_many_entries" };
      }
      allowedInput = requested;
    }
    let addChatId: string | null = null;
    if ("add_allowed_chat_id" in body && body.add_allowed_chat_id !== undefined && body.add_allowed_chat_id !== null) {
      const raw = body.add_allowed_chat_id;
      if (typeof raw !== "string" && typeof raw !== "number") {
        return { ok: false, error: "add_allowed_chat_id_must_be_string_or_number" };
      }
      const cleaned = String(raw).trim();
      if (!cleaned) {
        return { ok: false, error: "add_allowed_chat_id_must_be_non_empty" };
      }
      if (cleaned.length > TELEGRAM_MAX_CHAT_ID_CHARS) {
        return { ok: false, error: "add_allowed_chat_id_too_long" };
      }
      addChatId = cleaned;
    }

    const config = readStoredConfig();
    if (botTokenInput !== null) {
      // A new bot means a new update stream: drop the cached identity and
      // offset so nothing from the previous bot leaks into the new one.
      config.bot_token = botTokenInput;
      config.bot_username = "";
      config.last_update_id = 0;
      config.last_error = "";
    }
    if (body.clear_bot_token === true) {
      config.bot_token = "";
      config.bot_username = "";
    }
    if (allowedInput !== null) {
      config.allowed_chat_ids = allowedInput;
    }
    if (addChatId !== null && !config.allowed_chat_ids.includes(addChatId)) {
      config.allowed_chat_ids = [...config.allowed_chat_ids, addChatId].slice(0, TELEGRAM_MAX_ALLOWED_CHATS);
    }
    if ("mirror_proactive" in body) {
      config.mirror_proactive = body.mirror_proactive === true;
    }
    if ("enabled" in body) {
      config.enabled = body.enabled === true;
    }
    config.updated_at = new Date().toISOString();
    writeStoredConfig(config);

    // Restart or stop the polling loop according to the new state.
    if (config.enabled && config.bot_token.length > 0) {
      restartPollingLoop();
    } else {
      stop();
    }
    return { ok: true, ...getPublicConfig() };
  }

  function handleDeleteConfig(): TelegramConfigActionResult {
    stop();
    try {
      deps.deleteSetting(TELEGRAM_SETTINGS_KEY);
    } catch {
      // A failed delete must not block the stop; the config simply stays.
    }
    return { ok: true, ...getPublicConfig() };
  }

  async function handleTestConnection(body: unknown): Promise<TelegramTestConnectionResult> {
    const bodyObj = isPlainObject(body) ? body : {};
    const unsavedToken = typeof bodyObj.bot_token === "string" ? bodyObj.bot_token.trim() : "";
    const config = readStoredConfig();
    const token = unsavedToken || config.bot_token;
    if (!token) {
      return { ok: false, error: "no_bot_token" };
    }
    const response = await telegramApiCall<Record<string, unknown>>("getMe", token, {});
    if (!response.ok) {
      if (!unsavedToken) {
        recordLastError(response.error, config);
      }
      return { ok: false, error: response.error };
    }
    const me = response.result;
    const botId = typeof me.id === "number" ? me.id : normalizeTelegramUpdateId(me.id);
    const botUsername = typeof me.username === "string" ? me.username.trim() : "";
    const firstName = typeof me.first_name === "string" ? me.first_name.trim() : "";
    if (!unsavedToken) {
      // Cache the identity of the saved token for the public config view.
      config.bot_username = botUsername;
      config.last_error = "";
      writeStoredConfig(config);
    }
    return { ok: true, bot_id: botId, bot_username: botUsername, first_name: firstName };
  }

  return {
    getPublicConfig,
    handleGetConfig,
    handlePutConfig,
    handleDeleteConfig,
    handleTestConnection,
    start,
    stop,
    pollOnce: (timeoutSeconds: number = TELEGRAM_LONG_POLL_TIMEOUT_SECONDS) => pollOnceCore(timeoutSeconds),
    sendTextToChat,
    mirrorHubBotOutbound,
    isPollingActive: () => pollingActive,
  };
}
