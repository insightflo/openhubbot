/**
 * HubBot dual-auth & credential store.
 *
 * Design inspired by milind-soni/OpenMausBot (Apache-2.0):
 *   https://github.com/milind-soni/OpenMausBot
 * Copyright (c) 2026 OpenMausBot contributors — Apache License 2.0.
 * See THIRD_PARTY_LICENSES.md for the full attribution.
 *
 * This module only ever launches the *official* vendor CLIs
 * (`codex login --device-auth`, `claude auth login`, `grok login --device-auth`)
 * and parses their allow-listed authorization URLs / user codes. It never
 * scrapes browser cookies or proprietary OAuth intermediates.
 *
 * Licensed under AGPL-3.0 (see LICENSE); the Apache-2.0 design-derived portions
 * remain available under Apache-2.0 as described in THIRD_PARTY_LICENSES.md.
 */

import { chmodSync, existsSync, mkdirSync, readFileSync, renameSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import http from "node:http";
import https from "node:https";
import { lookup as dnsLookup } from "node:dns/promises";
import { createHash, randomBytes } from "node:crypto";
import { RequestValidationError, isPrivateIp, parseIpv6Words, resolvePublicHttpTarget } from "./broker/link_preview";
import { createPinnedLookup } from "./broker/web_fetch";
import { scrubVaultEnv } from "./broker/vault";

export type HubBotAuthType = "none" | "api_key" | "subscription";
export type HubBotCredentialMode = "inherit" | "own" | "none";
export type HubBotMode = "autonomous" | "builtin_stage1";
export type HubBotApiStyle = "openai" | "anthropic" | "gemini" | "cli" | "none";

export interface HubBotProviderSpec {
  id: string;
  label: string;
  auth_type: HubBotAuthType;
  api_style: HubBotApiStyle;
  default_base_url: string;
  default_model: string;
  requires_api_key: boolean;
  cli?: string;
  cli_args?: string[];
  supports_paste_code?: boolean;
  allow_hosts?: string[];
  allow_private_http?: boolean;
  /** Optional model catalog advertised to Web & Mobile (SSOT stays the hub). */
  models?: string[];
  /** Account signup / key issuance page (display + link only). */
  signup_url?: string;
  /** Login page used when the user links an existing account. */
  auth_url?: string;
  /** Free tier: the default endpoint answers without credentials. */
  free_tier?: boolean;
  /** Free models accept a missing API key; a linked account key stays optional. */
  api_key_optional_for_free?: boolean;
}

export const HUBBOT_PROVIDERS: readonly HubBotProviderSpec[] = [
  // --- API key & custom providers -----------------------------------------
  {
    id: "openai",
    label: "OpenAI",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.openai.com/v1",
    default_model: "gpt-4.1-mini",
    requires_api_key: true,
  },
  {
    id: "anthropic",
    label: "Anthropic (Claude)",
    auth_type: "api_key",
    api_style: "anthropic",
    default_base_url: "https://api.anthropic.com",
    default_model: "claude-sonnet-4-5",
    requires_api_key: true,
  },
  {
    id: "gemini",
    label: "Google Gemini",
    auth_type: "api_key",
    api_style: "gemini",
    default_base_url: "https://generativelanguage.googleapis.com",
    default_model: "gemini-2.5-flash",
    requires_api_key: true,
  },
  {
    id: "zai",
    label: "Z.AI · GLM Coding Plan",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.z.ai/api/coding/paas/v4",
    default_model: "glm-5.3",
    requires_api_key: true,
  },
  {
    id: "zhipu-bigmodel",
    label: "Zhipu BigModel (CN)",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://open.bigmodel.cn/api/coding/paas/v4",
    default_model: "glm-5.3",
    requires_api_key: true,
  },
  {
    id: "xai",
    label: "xAI (Grok API)",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.x.ai/v1",
    default_model: "grok-4",
    requires_api_key: true,
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.deepseek.com",
    default_model: "deepseek-chat",
    requires_api_key: true,
  },
  {
    id: "moonshot",
    label: "Moonshot (Kimi API)",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.moonshot.ai/v1",
    default_model: "kimi-k2",
    requires_api_key: true,
  },
  {
    id: "kimi-coding",
    label: "Kimi Coding Plan",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.kimi.com/coding/v1",
    default_model: "kimi-for-coding",
    requires_api_key: true,
  },
  {
    id: "qwen-cloud",
    label: "Qwen · DashScope",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    default_model: "qwen3-coder-plus",
    requires_api_key: true,
  },
  {
    id: "minimax",
    label: "MiniMax",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.minimax.io/v1",
    default_model: "MiniMax-M1",
    requires_api_key: true,
  },
  {
    id: "groq",
    label: "Groq",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.groq.com/openai/v1",
    default_model: "llama-3.3-70b-versatile",
    requires_api_key: true,
  },
  {
    id: "cerebras",
    label: "Cerebras",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://api.cerebras.ai/v1",
    default_model: "llama-3.3-70b",
    requires_api_key: true,
  },
  {
    id: "openrouter",
    label: "OpenRouter",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://openrouter.ai/api/v1",
    default_model: "openai/gpt-4.1-mini",
    requires_api_key: true,
  },
  {
    id: "opencode",
    label: "OpenCode Zen (Free)",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "https://opencode.ai/zen/v1",
    default_model: "deepseek-v4.1-flash-free",
    requires_api_key: false,
    models: ["deepseek-v4.1-flash-free", "big-pickle", "mimo-v2.6-flash-free", "nemotron-3.5-lightning-free"],
    signup_url: "https://opencode.ai/auth",
    auth_url: "https://opencode.ai/auth",
    free_tier: true,
    api_key_optional_for_free: true,
  },
  {
    id: "ollama",
    label: "Ollama (로컬)",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "http://127.0.0.1:11434/v1",
    default_model: "llama3.1",
    requires_api_key: false,
    allow_private_http: true,
  },
  {
    id: "anthropic-compat",
    label: "Custom Anthropic 호환",
    auth_type: "api_key",
    api_style: "anthropic",
    default_base_url: "https://api.anthropic.com",
    default_model: "claude-sonnet-4-5",
    requires_api_key: false,
    allow_private_http: true,
  },
  {
    id: "openai-compat",
    label: "Custom OpenAI 호환",
    auth_type: "api_key",
    api_style: "openai",
    default_base_url: "",
    default_model: "",
    requires_api_key: false,
    allow_private_http: true,
  },
  // --- Subscription / OAuth / CLI & OpenCodex gateway providers -----------
  {
    id: "chatgpt-sub",
    label: "ChatGPT 구독 (Codex Device Auth)",
    auth_type: "subscription",
    api_style: "cli",
    default_base_url: "",
    default_model: "gpt-5-codex",
    requires_api_key: false,
    cli: "codex",
    cli_args: ["login", "--device-auth"],
    allow_hosts: ["auth.openai.com", "chatgpt.com"],
  },
  {
    id: "claude-sub",
    label: "Claude 구독 (공식 CLI 로그인)",
    auth_type: "subscription",
    api_style: "cli",
    default_base_url: "",
    default_model: "claude-sonnet-4-5",
    models: ["claude-sonnet-4-5", "claude-opus-4-6", "claude-haiku-5-5"],
    requires_api_key: false,
    cli: "claude",
    cli_args: ["auth", "login"],
    supports_paste_code: true,
    allow_hosts: ["claude.com", "claude.ai", "console.anthropic.com", "platform.claude.com"],
  },
  {
    id: "grok-sub",
    label: "Grok 구독 (Device Auth)",
    auth_type: "subscription",
    api_style: "cli",
    default_base_url: "",
    default_model: "grok-4",
    models: ["grok-4"],
    requires_api_key: false,
    cli: "grok",
    cli_args: ["login", "--device-auth"],
    allow_hosts: ["x.ai", "grok.com", "accounts.x.ai"],
  },
  {
    id: "gemini-sub",
    label: "Gemini 구독 (공식 CLI 로그인)",
    auth_type: "subscription",
    api_style: "cli",
    default_base_url: "",
    default_model: "gemini-2.5-flash",
    models: ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-3-flash", "gemini-3-pro"],
    requires_api_key: false,
    cli: "gemini",
    allow_hosts: ["accounts.google.com", "oauth2.googleapis.com"],
  },
  {
    id: "ocx-proxy",
    label: "OpenCodex (ocx) 로컬 게이트웨이 (Codex·Claude·Kiro·ZCode·Copilot·Kimi·Antigravity 통합)",
    auth_type: "subscription",
    api_style: "openai",
    default_base_url: "http://127.0.0.1:8080/v1",
    default_model: "glm-zcode/glm-5.3",
    requires_api_key: false,
    allow_private_http: true,
  },
  {
    id: "oauth-bearer",
    label: "OAuth / 구독 토큰 직접 연결 (OpenAI·Z.AI·Kimi·Copilot 등)",
    auth_type: "subscription",
    api_style: "openai",
    default_base_url: "https://api.openai.com/v1",
    default_model: "gpt-4.1-mini",
    requires_api_key: false,
    allow_private_http: true,
  },
];

const PROVIDER_BY_ID = new Map(HUBBOT_PROVIDERS.map((p) => [p.id, p]));
/** Hidden vault bridge keyed by loaded HubBotConfig identity (never serialized). */
const HUBBOT_CONFIG_VAULT = new WeakMap<object, Record<string, StoredHubBotProviderCredential>>();
/** Last-seen stored secrets so shallow `{...config}` copies still redact safely. */
const HUBBOT_CONFIG_KNOWN_SECRETS = new Set<string>();

/**
 * Canonical provider ID resolution (opencodex-inspired alias table).
 * UIs, mobile clients and old configs have historically used several spellings;
 * every one of them must resolve to a single canonical catalog entry.
 */
export const HUBBOT_PROVIDER_ALIASES: Readonly<Record<string, string>> = Object.freeze({
  "ollama-compat": "ollama",
  custom: "ollama",
  "custom-openai": "openai-compat",
  litellm: "ollama",
  vllm: "ollama",
  "custom-anthropic": "anthropic-compat",
  "z.ai": "zai",
  glm: "zai",
  "glm-coding": "zai",
  grok: "xai",
  kimi: "kimi-coding",
  qwen: "qwen-cloud",
  dashscope: "qwen-cloud",
  ocx: "ocx-proxy",
  opencodex: "ocx-proxy",
  "opencode-zen": "opencode",
  "opencode.ai": "opencode",
});

export function normalizeHubBotProviderId(id: string): string {
  const raw = (id ?? "").trim();
  if (!raw) return "none";
  const lower = raw.toLowerCase();
  return HUBBOT_PROVIDER_ALIASES[lower] ?? lower;
}

// ---------------------------------------------------------------------------
// Decision model (2-tier router) config primitives
// ---------------------------------------------------------------------------

/**
 * Canonical decision-model modes. `off` is the only default: a hub that never
 * opted in must behave byte-identically to a hub without the feature.
 */
export const HUBBOT_DECISION_MODES = ["off", "shadow", "on"] as const;
export type HubBotDecisionMode = (typeof HUBBOT_DECISION_MODES)[number];
export const HUBBOT_DECISION_MODE_DEFAULT: HubBotDecisionMode = "off";
export const HUBBOT_DECISION_CONFIDENCE_MIN = 0.4;
export const HUBBOT_DECISION_CONFIDENCE_MAX = 0.95;
export const HUBBOT_DECISION_CONFIDENCE_DEFAULT = 0.7;

/** Never throws: unknown/empty values degrade to `"off"`. */
export function normalizeDecisionMode(value: unknown): HubBotDecisionMode {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return (HUBBOT_DECISION_MODES as readonly string[]).includes(raw)
    ? (raw as HubBotDecisionMode)
    : HUBBOT_DECISION_MODE_DEFAULT;
}

/** Clamps the code-side fast-path threshold into the canonical 0.40..0.95 band. */
export function clampDecisionConfidenceThreshold(value: unknown): number {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return HUBBOT_DECISION_CONFIDENCE_DEFAULT;
  const rounded = Math.round(num * 100) / 100;
  return Math.min(HUBBOT_DECISION_CONFIDENCE_MAX, Math.max(HUBBOT_DECISION_CONFIDENCE_MIN, rounded));
}

/**
 * Persistence-level slug for a decision provider id. Alias resolution lives in
 * `hubbot_decision.ts` (the catalog owner) so this module never imports it.
 */
export function normalizeDecisionProviderSlug(value: unknown): string {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return raw || "none";
}

/** Persistence-level slug for a fallback provider id (blank -> `none`). */
function normalizeHubBotFallbackProvider(value: unknown): string {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  if (!raw) return "none";
  // `custom-openai` and `openai-compat` are the same custom OpenAI-compatible
  // provider; the frontier/fallback slots persist the canonical id.
  return raw === "custom-openai" ? "openai-compat" : raw;
}

/** Allowed reasoning effort levels for the optional Frontier (심화) slot ("" = provider default). */
export const HUBBOT_FRONTIER_REASONING_EFFORT_LEVELS = [
  "",
  "auto",
  "off",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
] as const;
export type HubBotFrontierReasoningEffort = (typeof HUBBOT_FRONTIER_REASONING_EFFORT_LEVELS)[number];

/** Returns the canonical Frontier effort level, or null for unknown spellings. */
export function normalizeHubBotFrontierReasoningEffort(value: unknown): HubBotFrontierReasoningEffort | null {
  if (value === undefined || value === null) return "";
  if (typeof value !== "string") return null;
  const raw = value.trim().toLowerCase();
  return (HUBBOT_FRONTIER_REASONING_EFFORT_LEVELS as readonly string[]).includes(raw)
    ? raw as HubBotFrontierReasoningEffort
    : null;
}

/** Built-in web search providers (Firecrawl is the default, Tavily the secondary). */
export const HUBBOT_WEB_SEARCH_PROVIDERS = ["firecrawl", "tavily"] as const;
export type HubBotWebSearchProvider = (typeof HUBBOT_WEB_SEARCH_PROVIDERS)[number];

/** Returns the canonical web search provider; anything but "tavily" falls back to "firecrawl". */
export function normalizeHubBotWebSearchProvider(value: unknown): HubBotWebSearchProvider {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return raw === "tavily" ? "tavily" : "firecrawl";
}

/** Upper bound for the ordered automatic-failover chain (`fallback_models`). */
export const HUBBOT_FALLBACK_MODELS_MAX = 6;

/** Per-slot credential policy: inherit vault, keep an own copy, or explicit none. */
export function normalizeHubBotCredentialMode(value: unknown): HubBotCredentialMode | null {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return raw === "inherit" || raw === "own" || raw === "none" ? raw : null;
}

/** Legacy stored configs without an explicit mode derive it from the slot key. */
function legacyHubBotCredentialMode(rawMode: unknown, rawKey: unknown): HubBotCredentialMode {
  return normalizeHubBotCredentialMode(rawMode) ?? (asTrimmedString(rawKey) ? "own" : "none");
}

/** One ordered failover tier. `api_key` stays server-side only. */
export interface HubBotFallbackModelConfig {
  provider: string;
  model: string;
  base_url: string;
  api_key: string;
  credential_mode?: HubBotCredentialMode;
}

/** Masked public view of one failover tier (never carries the raw key). */
export interface HubBotPublicFallbackModel {
  provider: string;
  model: string;
  base_url: string;
  has_api_key: boolean;
  api_key_hint: string;
  credential_mode: HubBotCredentialMode;
}

/**
 * Write-side shape of one `fallback_models` entry in `PUT /api/hubbot/config`.
 * `api_key` is write-only; `clear_api_key: true` wipes only this entry's key.
 */
export interface HubBotFallbackModelPatch {
  provider?: unknown;
  model?: unknown;
  base_url?: unknown;
  api_key?: unknown;
  clear_api_key?: unknown;
  credential_mode?: unknown;
}

/**
 * Normalizes one chain entry. Returns null for disabled (`none`) or incomplete
 * (blank provider/model) entries so they are dropped instead of persisted.
 */
function normalizeHubBotFallbackModel(raw: unknown): HubBotFallbackModelConfig | null {
  if (!raw || typeof raw !== "object") return null;
  const entry = raw as Record<string, unknown>;
  const provider = normalizeHubBotFallbackProvider(entry.provider);
  const model = asTrimmedString(entry.model).slice(0, 120);
  if (provider === "none" || !model) return null;
  const mode = normalizeHubBotCredentialMode(entry.credential_mode);
  return {
    provider,
    model,
    base_url: normalizeHubBotBaseUrl(asTrimmedString(entry.base_url)),
    api_key: asTrimmedString(entry.api_key),
    ...(mode ? { credential_mode: mode } : {}),
  };
}

function normalizeHubBotFallbackModels(raw: unknown): HubBotFallbackModelConfig[] {
  if (!Array.isArray(raw)) return [];
  const out: HubBotFallbackModelConfig[] = [];
  for (const item of raw) {
    const entry = normalizeHubBotFallbackModel(item);
    if (entry) out.push(entry);
    if (out.length >= HUBBOT_FALLBACK_MODELS_MAX) break;
  }
  return out;
}

/**
 * Applies a client-supplied chain with strict per-entry key scoping: a stored
 * tier is matched by (provider, model) identity (the old index slot is only a
 * last-resort fallback), and its key survives only while the base_url is
 * unchanged. Removed or reordered tiers never lend another tier's key or
 * endpoint, and a cleared key never resurrects on an unrelated edit. A key is
 * never carried to another provider or endpoint (that would be a credential
 * leak).
 */
function applyHubBotFallbackModelsPatch(
  current: readonly HubBotFallbackModelConfig[],
  patch: readonly HubBotFallbackModelPatch[],
  resolveVaultBaseUrl?: (provider: string) => string,
  persistVaultKey?: (provider: string, baseUrl: string, model: string, apiKey: string) => void,
): HubBotFallbackModelConfig[] {
  const out: HubBotFallbackModelConfig[] = [];
  const canonicalBaseUrl = (provider: string, rawBaseUrl: string): string =>
    normalizeHubBotBaseUrl(asTrimmedString(rawBaseUrl))
    || normalizeHubBotBaseUrl(getHubBotProvider(provider)?.default_base_url ?? "");
  patch.forEach((raw, index) => {
    if (out.length >= HUBBOT_FALLBACK_MODELS_MAX) return;
    const entry = normalizeHubBotFallbackModel({ ...(raw ?? {}), api_key: "" });
    if (!entry) return;
    const explicitMode = normalizeHubBotCredentialMode(raw?.credential_mode);
    if (raw?.credential_mode !== undefined && raw?.credential_mode !== null && raw?.credential_mode !== "" && !explicitMode) {
      throw new RequestValidationError("credential_mode must be one of inherit, own, none");
    }
    const sameSlot = current[index];
    const sameProviderSlot = sameSlot?.provider === entry.provider ? sameSlot : undefined;
    const previous =
      (sameProviderSlot?.model === entry.model ? sameProviderSlot : undefined)
      ?? current.find((c) => c.provider === entry.provider && c.model === entry.model)
      ?? sameProviderSlot;
    const previousMode = previous
      ? legacyHubBotCredentialMode(previous.credential_mode, previous.api_key)
      : "none";
    const explicitBaseUrl = normalizeHubBotBaseUrl(asTrimmedString(entry.base_url));
    if (explicitBaseUrl) {
      entry.base_url = explicitBaseUrl;
    } else if (previous) {
      entry.base_url = canonicalBaseUrl(previous.provider, previous.base_url);
    } else if (typeof resolveVaultBaseUrl === "function" && (explicitMode === "inherit" || explicitMode === undefined)) {
      entry.base_url = normalizeHubBotBaseUrl(asTrimmedString(resolveVaultBaseUrl(entry.provider)))
        || canonicalBaseUrl(entry.provider, "");
    } else {
      entry.base_url = canonicalBaseUrl(entry.provider, "");
    }
    // Explicit mode `inherit` with an omitted endpoint follows the vault endpoint.
    if (!explicitBaseUrl && explicitMode === "inherit" && typeof resolveVaultBaseUrl === "function") {
      const vaultBase = normalizeHubBotBaseUrl(asTrimmedString(resolveVaultBaseUrl(entry.provider)));
      if (vaultBase) entry.base_url = vaultBase;
    }
    const suppliedKey = asTrimmedString(raw?.api_key);
    const previousBaseUrl = previous
      ? comparableHubBotBaseUrl(canonicalBaseUrl(previous.provider, previous.base_url))
      : "";
    const nextBaseUrl = comparableHubBotBaseUrl(entry.base_url);
    const sameEndpoint = Boolean(previous) && previousBaseUrl === nextBaseUrl;
    if (raw?.clear_api_key === true) {
      entry.api_key = "";
      entry.credential_mode = "none";
    } else if (suppliedKey) {
      entry.api_key = suppliedKey;
      entry.credential_mode = "own";
      if (typeof persistVaultKey === "function") {
        persistVaultKey(entry.provider, entry.base_url, entry.model, suppliedKey);
      }
    } else if (explicitMode) {
      entry.credential_mode = explicitMode;
      if (explicitMode === "inherit") {
        // Inherited keys are hydrated at read/use time; never store a copy.
        entry.api_key = "";
      } else if (explicitMode === "none") {
        entry.api_key = "";
      } else {
        entry.api_key = sameEndpoint ? (previous?.api_key ?? "") : "";
      }
    } else {
      entry.credential_mode = previousMode;
      entry.api_key = sameEndpoint ? (previous?.api_key ?? "") : "";
    }
    out.push(entry);
  });
  return out;
}

function publicHubBotFallbackModels(models: readonly HubBotFallbackModelConfig[]): HubBotPublicFallbackModel[] {
  return models.map((entry) => ({
    provider: entry.provider,
    model: entry.model,
    base_url: entry.base_url,
    has_api_key: Boolean(entry.api_key),
    api_key_hint: maskSecret(entry.api_key),
    credential_mode: legacyHubBotCredentialMode(entry.credential_mode, entry.api_key),
  }));
}

export const HUBBOT_CONFIG_SETTING_KEY = "hubbot_config";
export const HUBBOT_CREDENTIALS_FILENAME = "hubbot-credentials.json";
export const HUBBOT_AUTH_FLOW_TTL_MS = 10 * 60_000;
// How long /auth/start waits for the CLI to emit its authorization URL / user code.
export const HUBBOT_AUTH_SIGNAL_WAIT_MS = 1_500;
/** Subscription CLI probe results are reusable for 60s (config reads stay fast). */
export const HUBBOT_CLI_PROBE_CACHE_TTL_MS = 60_000;
export const HUBBOT_STALL_THRESHOLD_DEFAULT = 15;
export const HUBBOT_STALL_THRESHOLD_MIN = 5;
export const HUBBOT_STALL_THRESHOLD_MAX = 240;
const REFRESH_MARGIN_MS = 2 * 60_000;

/** Clamps the stall watchdog threshold into the canonical 5..240 minute band. */
export function clampStallThresholdMinutes(value: unknown): number {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return HUBBOT_STALL_THRESHOLD_DEFAULT;
  return Math.min(HUBBOT_STALL_THRESHOLD_MAX, Math.max(HUBBOT_STALL_THRESHOLD_MIN, Math.round(num)));
}

export function getHubBotProvider(id: string): HubBotProviderSpec | null {
  return PROVIDER_BY_ID.get(normalizeHubBotProviderId(id)) ?? null;
}

export function isSubscriptionProvider(provider: string): boolean {
  const spec = getHubBotProvider(provider);
  return spec?.auth_type === "subscription";
}

export function providerDefaultBaseUrl(provider: string): string {
  return getHubBotProvider(provider)?.default_base_url ?? "";
}

export function providerDefaultModel(provider: string): string {
  return getHubBotProvider(provider)?.default_model ?? "";
}

export interface HubBotSettingStore {
  getSetting(key: string): string | null;
  setSetting(key: string, value: string): void;
  deleteSetting(key: string): void;
  dbPath?: string;
  credentialsPath?: string;
}

/**
 * What HubBot does while "ask before acting" is on: "ask_each" shows a card for
 * every act; "operator" finishes reversible work inside the hub by itself and
 * keeps the card for money, deletion, sending outside, deploys, secrets and
 * direction (the Rust engine's `autonomy.rs` holds the rules).
 */
export type HubBotActionAutonomy = "ask_each" | "operator";

/** Anything but the exact opt-in asks about every act. */
export function normalizeHubBotActionAutonomy(raw: unknown): HubBotActionAutonomy {
  return raw === "operator" ? "operator" : "ask_each";
}

/**
 * Whether the owner is asked about a deploy that was tested, reviewed and
 * backed up and that can be undone: "ask" always asks, "verified" lets it go
 * and tells the result (broker/verified_deploys.ts).
 */
export type HubBotDeployAutonomy = "ask" | "verified";

export function normalizeHubBotDeployAutonomy(raw: unknown): HubBotDeployAutonomy {
  return raw === "verified" ? "verified" : "ask";
}

export interface HubBotConfig {
  provider: string;
  auth_type: HubBotAuthType;
  model: string;
  base_url: string;
  api_key: string;
  oauth_token: string;
  oauth_refresh_token: string;
  oauth_refresh_url: string;
  confirm_before_action: boolean;
  action_autonomy: HubBotActionAutonomy;
  deploy_autonomy: HubBotDeployAutonomy;
  auto_welcome: boolean;
  proactive_watchdog: boolean;
  stall_threshold_minutes: number;
  system_prompt_extra: string;
  /** User IANA timezone ("" = auto). */
  user_timezone: string;
  /** Reasoning effort knob for the main brain (additive; `auto` by default). */
  reasoning_effort: HubBotReasoningEffort;
  /** 2-tier decision model (additive; `off` by default). */
  decision_mode: HubBotDecisionMode;
  decision_provider: string;
  decision_model: string;
  decision_base_url: string;
  decision_api_key: string;
  decision_credential_mode: HubBotCredentialMode;
  decision_confidence_threshold: number;
  /** Optional automatic LLM failover tier (additive; `none` disables it). */
  fallback_provider: string;
  fallback_model: string;
  fallback_base_url: string;
  /** Never echoed back through the public config surface. */
  fallback_api_key: string;
  fallback_credential_mode: HubBotCredentialMode;
  /** Ordered failover chain; entry [0] always mirrors the flat `fallback_*` fields. */
  fallback_models: HubBotFallbackModelConfig[];
  /** Optional Frontier (심화) model slot (additive; `none` disables it). */
  frontier_provider: string;
  frontier_model: string;
  frontier_base_url: string;
  /** Write-only: never echoed back through the public config surface. */
  frontier_api_key: string;
  frontier_credential_mode: HubBotCredentialMode;
  frontier_reasoning_effort: HubBotFrontierReasoningEffort;
  /** Built-in web search provider tried first (`firecrawl` by default). */
  web_search_provider: HubBotWebSearchProvider;
  /** Write-only: never echoed back through the public config surface. */
  firecrawl_api_key: string;
  /** Write-only: never echoed back through the public config surface. */
  tavily_api_key: string;
}

export interface HubBotPublicConfig {
  mode: HubBotMode;
  provider: string;
  auth_type: HubBotAuthType;
  model: string;
  base_url: string;
  has_api_key: boolean;
  api_key_hint: string;
  has_oauth_token: boolean;
  oauth_token_hint: string;
  oauth_refresh_url: string;
  confirm_before_action: boolean;
  action_autonomy: HubBotActionAutonomy;
  deploy_autonomy: HubBotDeployAutonomy;
  auto_welcome: boolean;
  proactive_watchdog: boolean;
  stall_threshold_minutes: number;
  system_prompt_extra: string;
  user_timezone: string;
  resolved_timezone: string;
  /** Normalized reasoning effort level for the main brain (`auto` = provider default). */
  reasoning_effort: HubBotReasoningEffort;
  /** Model-aware reasoning capability surface for the active provider+model. */
  reasoning_capabilities: HubBotReasoningCapabilities;
  configured: boolean;
  decision_mode: HubBotDecisionMode;
  /** Always synchronized with `decision_mode !== "off"`. */
  decision_enabled: boolean;
  decision_provider: string;
  decision_model: string;
  decision_base_url: string;
  decision_credential_mode: HubBotCredentialMode;
  has_decision_api_key: boolean;
  /** Additive boolean mirror of `has_decision_api_key` (client `저장됨` wording). */
  decision_api_key_configured: boolean;
  decision_api_key_hint: string;
  decision_confidence_threshold: number;
  /** Optional automatic LLM failover tier (additive; `none` disables it). */
  fallback_provider: string;
  fallback_model: string;
  fallback_base_url: string;
  fallback_credential_mode: HubBotCredentialMode;
  has_fallback_api_key: boolean;
  fallback_api_key_hint: string;
  /** Masked ordered failover chain (additive; flat fields mirror entry [0]). */
  fallback_models: HubBotPublicFallbackModel[];
  /** Optional Frontier (심화) model slot (additive; `none` disables it). */
  frontier_provider: string;
  frontier_model: string;
  frontier_base_url: string;
  frontier_credential_mode: HubBotCredentialMode;
  has_frontier_api_key: boolean;
  frontier_api_key_hint: string;
  frontier_reasoning_effort: HubBotFrontierReasoningEffort;
  /** Built-in web search provider tried first (additive; `firecrawl` by default). */
  web_search_provider: HubBotWebSearchProvider;
  has_firecrawl_api_key: boolean;
  firecrawl_api_key_hint: string;
  has_tavily_api_key: boolean;
  tavily_api_key_hint: string;
}

interface StoredHubBotProviderCredential {
  api_key?: string;
  base_url?: string;
  model?: string;
}

interface StoredHubBotConfig {
  provider?: string;
  auth_type?: HubBotAuthType;
  model?: string;
  base_url?: string;
  api_key?: string;
  oauth_refresh_url?: string;
  confirm_before_action?: boolean;
  action_autonomy?: string;
  deploy_autonomy?: string;
  auto_welcome?: boolean;
  proactive_watchdog?: boolean;
  stall_threshold_minutes?: number;
  system_prompt_extra?: string;
  user_timezone?: string;
  reasoning_effort?: string;
  decision_mode?: string;
  decision_provider?: string;
  decision_model?: string;
  decision_base_url?: string;
  decision_api_key?: string;
  decision_credential_mode?: string;
  decision_confidence_threshold?: number;
  fallback_provider?: string;
  fallback_model?: string;
  fallback_base_url?: string;
  fallback_api_key?: string;
  fallback_credential_mode?: string;
  fallback_models?: Array<Partial<HubBotFallbackModelConfig>>;
  frontier_provider?: string;
  frontier_model?: string;
  frontier_base_url?: string;
  frontier_api_key?: string;
  frontier_credential_mode?: string;
  frontier_reasoning_effort?: string;
  web_search_provider?: string;
  firecrawl_api_key?: string;
  tavily_api_key?: string;
  /** Per-provider credential vault (write-only; never leaves the stored blob). */
  provider_credentials?: Record<string, StoredHubBotProviderCredential>;
}

interface HubBotCredentialsFile {
  version: 1;
  providers: Record<string, {
    oauth_token?: string;
    oauth_refresh_token?: string;
    oauth_refresh_url?: string;
    updated_at?: string;
  }>;
}

const API_KEY_RE = /\b(?:sk|rk|pk|ak|gsk|xai|or)-[A-Za-z0-9_\-]{8,}\b/g;
const BEARER_RE = /\bBearer\s+[A-Za-z0-9._\-]{8,}/gi;

export function maskSecret(secret: string): string {
  const value = (secret ?? "").trim();
  if (!value) return "";
  if (value.length <= 8) return "••••";
  return `${value.slice(0, 4)}••••${value.slice(-4)}`;
}

export function redactSecrets(input: unknown, extraSecrets: string[] = []): string {
  let text = typeof input === "string" ? input : (() => {
    try {
      return JSON.stringify(input);
    } catch {
      return String(input);
    }
  })();
  for (const secret of extraSecrets) {
    const value = (secret ?? "").trim();
    if (value.length >= 4) {
      text = text.split(value).join("***");
    }
  }
  text = text.replace(API_KEY_RE, "***");
  text = text.replace(BEARER_RE, "Bearer ***");
  return text;
}

function credentialsPath(host: HubBotSettingStore): string {
  if (host.credentialsPath) return host.credentialsPath;
  const dbPath = host.dbPath ?? process.env.CLAUDE_PEERS_DB ?? join(process.env.HOME ?? ".", ".claude-peers.db");
  return join(dirname(dbPath), HUBBOT_CREDENTIALS_FILENAME);
}

/**
 * Structured 503-mapped failure for credential/setting persistence.
 * Routes translate this into `{ ok: false, error: code, message }` so clients
 * see a retryable "store unavailable" state instead of an opaque 500.
 */
export class HubBotStoreError extends Error {
  readonly code = "hubbot_store_unavailable";
  readonly status = 503;

  constructor(message: string) {
    super(message);
    this.name = "HubBotStoreError";
  }
}

/**
 * Defensive string coercion for values hydrated from SQLite/JSON storage:
 * a corrupted (non-string) field must never throw on `.trim()`.
 */
export function asTrimmedString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value.trim() : fallback;
}

export class HubBotCredentialStore {
  // mtime+size cache (same pattern as broker bundleHashCache): repeated
  // loadHubBotConfig() calls during snapshots avoid readFileSync + JSON.parse.
  private cache: { exists: boolean; mtimeMs: number; size: number; at: number; data: HubBotCredentialsFile } | null = null;

  constructor(private readonly path: string) {}

  private static empty(): HubBotCredentialsFile {
    return { version: 1, providers: {} };
  }

  read(): HubBotCredentialsFile {
    const cached = this.cache;
    try {
      const stat = statSync(this.path);
      if (cached && cached.exists && cached.mtimeMs === stat.mtimeMs && cached.size === stat.size) {
        return cached.data;
      }
      const parsed = JSON.parse(readFileSync(this.path, "utf-8")) as HubBotCredentialsFile;
      const data = !parsed || typeof parsed !== "object" || !parsed.providers
        ? HubBotCredentialStore.empty()
        : { version: 1, providers: parsed.providers };
      this.cache = { exists: true, mtimeMs: stat.mtimeMs, size: stat.size, at: Date.now(), data };
      return data;
    } catch {
      // Missing/unreadable file: keep a 1s negative cache so snapshot reads are
      // cheap, but never hide a file created out-of-band for long.
      if (cached && !cached.exists && Date.now() - cached.at < 1000) return cached.data;
      const data = HubBotCredentialStore.empty();
      this.cache = { exists: false, mtimeMs: 0, size: 0, at: Date.now(), data };
      return data;
    }
  }

  write(data: HubBotCredentialsFile): void {
    const dir = dirname(this.path);
    try {
      mkdirSync(dir, { recursive: true, mode: 0o700 });
      chmodSync(dir, 0o700);
    } catch { /* Best effort: some PaaS mounts reject chmod. */ }
    const tmp = `${this.path}.${process.pid}.${randomBytes(4).toString("hex")}.tmp`;
    try {
      writeFileSync(tmp, `${JSON.stringify(data, null, 2)}\n`, { mode: 0o600 });
      try { chmodSync(tmp, 0o600); } catch { /* ignore */ }
      renameSync(tmp, this.path);
      try { chmodSync(this.path, 0o600); } catch { /* ignore */ }
    } catch {
      try { if (existsSync(tmp)) unlinkSync(tmp); } catch { /* best effort */ }
      throw new HubBotStoreError("허브봇 인증 정보 저장에 실패했습니다.");
    }
    this.cache = null;
  }

  getProvider(provider: string): { oauth_token?: string; oauth_refresh_token?: string; oauth_refresh_url?: string } {
    return this.read().providers[provider] ?? {};
  }

  setProvider(provider: string, value: { oauth_token?: string; oauth_refresh_token?: string; oauth_refresh_url?: string }): void {
    const data = this.read();
    data.providers[provider] = {
      ...(value.oauth_token ? { oauth_token: value.oauth_token } : {}),
      ...(value.oauth_refresh_token ? { oauth_refresh_token: value.oauth_refresh_token } : {}),
      ...(value.oauth_refresh_url ? { oauth_refresh_url: value.oauth_refresh_url } : {}),
      updated_at: new Date().toISOString(),
    };
    this.write(data);
  }

  deleteProvider(provider: string): void {
    const data = this.read();
    if (!(provider in data.providers)) return;
    delete data.providers[provider];
    this.write(data);
  }

  clear(): void {
    this.cache = null;
    try {
      if (existsSync(this.path)) unlinkSync(this.path);
    } catch { /* ignore */ }
  }
}

export function hubBotCredentialStoreFor(host: HubBotSettingStore): HubBotCredentialStore {
  return new HubBotCredentialStore(credentialsPath(host));
}

function readStoredConfig(host: HubBotSettingStore): StoredHubBotConfig {
  try {
    const raw = host.getSetting(HUBBOT_CONFIG_SETTING_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as StoredHubBotConfig;
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function normalizeStoredProviderCredentials(raw: unknown): Record<string, StoredHubBotProviderCredential> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const out: Record<string, StoredHubBotProviderCredential> = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    const id = key.trim().toLowerCase();
    if (!id || !value || typeof value !== "object" || Array.isArray(value)) continue;
    const entry = value as Record<string, unknown>;
    const api_key = asTrimmedString(entry.api_key);
    const base_url = normalizeHubBotBaseUrl(asTrimmedString(entry.base_url));
    const model = asTrimmedString(entry.model).slice(0, 120);
    if (!api_key && !base_url && !model) continue;
    out[id] = {
      ...(api_key ? { api_key } : {}),
      ...(base_url ? { base_url } : {}),
      ...(model ? { model } : {}),
    };
  }
  return out;
}

function effectiveHubBotProviderBaseUrl(provider: string, baseUrl: string): string {
  const id = normalizeHubBotProviderId(provider);
  return normalizeHubBotBaseUrl(asTrimmedString(baseUrl))
    || normalizeHubBotBaseUrl(getHubBotProvider(id)?.default_base_url ?? "");
}

function hubBotVaultCredentialMatches(
  entry: StoredHubBotProviderCredential | undefined,
  provider: string,
  baseUrl: string,
): boolean {
  if (!entry || !asTrimmedString(entry.api_key)) return false;
  const targetProvider = normalizeHubBotProviderId(provider);
  if (!targetProvider || targetProvider === "none") return false;
  const targetUrl = comparableHubBotBaseUrl(effectiveHubBotProviderBaseUrl(targetProvider, baseUrl));
  const rawEntryUrl = normalizeHubBotBaseUrl(asTrimmedString(entry.base_url));
  if (targetProvider === "openai-compat" || targetProvider === "anthropic-compat") {
    // Custom compatible providers require a STRICT non-empty endpoint match:
    // a legacy vault row without base_url must never match a custom URL.
    const entryUrl = comparableHubBotBaseUrl(rawEntryUrl);
    return Boolean(entryUrl) && entryUrl === targetUrl;
  }
  const entryUrl = comparableHubBotBaseUrl(
    effectiveHubBotProviderBaseUrl(targetProvider, rawEntryUrl),
  );
  return Boolean(targetUrl) && entryUrl === targetUrl;
}

function hubBotVaultEntryFor(
  vault: Record<string, StoredHubBotProviderCredential>,
  provider: string,
): StoredHubBotProviderCredential | undefined {
  const id = normalizeHubBotProviderId(provider);
  return vault[id] ?? vault[provider.trim().toLowerCase()];
}

function hubBotVaultApiKeyFor(
  vault: Record<string, StoredHubBotProviderCredential>,
  provider: string,
  baseUrl: string,
): string {
  const entry = hubBotVaultEntryFor(vault, provider);
  return hubBotVaultCredentialMatches(entry, provider, baseUrl) ? asTrimmedString(entry?.api_key) : "";
}

/** Explicit decision-provider id -> credential vault provider id. */
function hubBotDecisionVaultProvider(decisionProvider: string): string {
  switch (normalizeDecisionProviderSlug(decisionProvider)) {
    case "openai-nano":
    case "openai":
      return "openai";
    case "anthropic-haiku":
    case "anthropic":
      return "anthropic";
    case "google-flash-lite":
    case "google-decision":
    case "gemini":
      return "gemini";
    case "zai-flash":
      return "zai";
    case "local-ollama":
    case "ollama":
      return "ollama";
    case "custom-openai":
    case "openai-compat":
      return "openai-compat";
    case "opencode":
      return "opencode";
    case "ocx-proxy":
      return "ocx-proxy";
    default:
      return "";
  }
}

function isGeminiDecisionProvider(decisionProvider: string): boolean {
  const slug = normalizeDecisionProviderSlug(decisionProvider);
  return slug === "google-flash-lite" || slug === "google-decision" || slug === "gemini";
}

/** Returns a vault entry when a decision slot inherits from its mapped provider. */
function hubBotDecisionVaultEntry(
  vault: Record<string, StoredHubBotProviderCredential>,
  decisionProvider: string,
  decisionBaseUrl: string,
  decisionDefaultBaseUrl: string,
): StoredHubBotProviderCredential | undefined {
  const vaultProvider = hubBotDecisionVaultProvider(decisionProvider);
  if (!vaultProvider) return undefined;
  const entry = hubBotVaultEntryFor(vault, vaultProvider);
  if (!entry || !asTrimmedString(entry.api_key)) return undefined;
  const slotBase = normalizeHubBotBaseUrl(decisionBaseUrl);
  const entryBase = normalizeHubBotBaseUrl(asTrimmedString(entry.base_url));
  if (isGeminiDecisionProvider(decisionProvider) && vaultProvider === "gemini") {
    const slotRoot = geminiApiRoot(slotBase || decisionDefaultBaseUrl || "https://generativelanguage.googleapis.com");
    const entryRoot = geminiApiRoot(entryBase || "https://generativelanguage.googleapis.com");
    // Empty decision base inherits the gemini vault entry directly.
    return !slotBase || comparableHubBotBaseUrl(slotRoot) === comparableHubBotBaseUrl(entryRoot)
      ? entry
      : undefined;
  }
  const slotEffective = normalizeHubBotBaseUrl(slotBase)
    || normalizeHubBotBaseUrl(decisionDefaultBaseUrl);
  if (!slotBase && !slotEffective) return entry;
  if (
    (vaultProvider === "openai-compat" || vaultProvider === "anthropic-compat")
    && !entryBase
  ) {
    return undefined;
  }
  const entryEffective = entryBase || normalizeHubBotBaseUrl(getHubBotProvider(vaultProvider)?.default_base_url ?? "");
  return comparableHubBotBaseUrl(slotEffective) === comparableHubBotBaseUrl(entryEffective)
    ? entry
    : undefined;
}

/** Hydrates one inherit-mode provider slot from the vault (never mutates vault). */
function hydrateHubBotInheritSlot(
  vault: Record<string, StoredHubBotProviderCredential>,
  provider: string,
  baseUrl: string,
): { baseUrl: string; apiKey: string } | null {
  const entry = hubBotVaultEntryFor(vault, provider);
  if (!hubBotVaultCredentialMatches(entry, provider, baseUrl)) return null;
  const vaultBase = normalizeHubBotBaseUrl(asTrimmedString(entry?.base_url));
  const slotBase = normalizeHubBotBaseUrl(baseUrl);
  return {
    baseUrl: slotBase || vaultBase || effectiveHubBotProviderBaseUrl(provider, ""),
    apiKey: asTrimmedString(entry?.api_key),
  };
}

/**
 * Canonical endpoint of ONE credential slot (primary / frontier / fallback /
 * chain entry), resolved in a single precedence order:
 *   explicit value -> catalog default.
 *
 * Both the stored (`previous`) and the incoming (`next`) side of a save run
 * through this helper, which is what keeps a legacy record with a BLANK
 * endpoint from looking "changed" against the catalog default the incoming
 * side backfills (a false endpoint change would wipe an endpoint-bound key).
 * A legacy blank stored endpoint resolves ONLY to the catalog default, never to
 * `vault[provider].base_url`. Callers pass `useVaultBaseUrl` only when the
 * slot's provider is actively being switched and the incoming `base_url` was
 * omitted (`모델 설정` tab), so the custom endpoint saved for that provider is
 * restored without letting another tier's vault endpoint leak into this slot.
 */
function canonicalHubBotSlotBaseUrl(
  vault: Record<string, StoredHubBotProviderCredential>,
  provider: string,
  candidate: string,
  useVaultBaseUrl = false,
): string {
  const direct = normalizeHubBotBaseUrl(asTrimmedString(candidate));
  if (direct) return direct;
  if (useVaultBaseUrl) {
    const fromVault = normalizeHubBotBaseUrl(asTrimmedString(hubBotVaultEntryFor(vault, provider)?.base_url));
    if (fromVault) return fromVault;
  }
  return normalizeHubBotBaseUrl(getHubBotProvider(provider)?.default_base_url ?? "");
}

/**
 * Writes one per-provider credential row. `clearKey` is the ONLY path that
 * removes a stored key, and only an explicit user `clear_api_key` may ask for
 * it; unrelated saves and endpoint changes never delete a vault entry.
 */
function persistHubBotVaultCredential(
  vault: Record<string, StoredHubBotProviderCredential>,
  provider: string,
  baseUrl: string,
  model: string,
  apiKey: string,
  clearKey = false,
): void {
  const id = normalizeHubBotProviderId(provider);
  if (!id || id === "none") return;
  const entry: StoredHubBotProviderCredential = { ...(vault[id] ?? {}) };
  const normalizedBase = normalizeHubBotBaseUrl(baseUrl);
  const trimmedModel = asTrimmedString(model).slice(0, 120);
  const trimmedKey = asTrimmedString(apiKey);
  // Never rebind an existing stored key to a DIFFERENT endpoint when this
  // write carries no new key. Otherwise an unrelated save after a base_url
  // change silently mutates {oldUrl, key} into {newUrl, key}.
  if (
    !clearKey
    && !trimmedKey
    && entry.api_key
    && normalizedBase
    && comparableHubBotBaseUrl(normalizedBase) !== comparableHubBotBaseUrl(entry.base_url ?? "")
  ) {
    return;
  }
  if (normalizedBase) entry.base_url = normalizedBase;
  if (trimmedModel) entry.model = trimmedModel;
  if (clearKey) delete entry.api_key;
  else if (trimmedKey) entry.api_key = trimmedKey;
  if (Object.keys(entry).length) vault[id] = entry;
  else delete vault[id];
}

function normalizeAuthType(value: unknown): HubBotAuthType | null {
  return value === "none" || value === "api_key" || value === "subscription" ? value : null;
}

// ---------------------------------------------------------------------------
// User IANA timezone helpers
// ---------------------------------------------------------------------------

/** Returns a trimmed IANA timezone if valid, else "" (never throws; "" = auto). */
export function normalizeOptionalIanaTimeZone(raw: unknown): string {
  const value = typeof raw === "string" ? raw.trim() : "";
  if (!value) return "";
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: value });
    return value;
  } catch {
    return "";
  }
}

/** Resolves the effective user timezone: configured -> env -> system -> UTC. */
export function resolveHubBotUserTimeZone(configured?: string | null): string {
  const fromConfig = normalizeOptionalIanaTimeZone(configured);
  if (fromConfig) return fromConfig;
  const fromEnv = normalizeOptionalIanaTimeZone(process.env.HUBBOT_TIMEZONE);
  if (fromEnv) return fromEnv;
  try {
    const system = Intl.DateTimeFormat().resolvedOptions().timeZone;
    const fromSystem = normalizeOptionalIanaTimeZone(system);
    if (fromSystem) return fromSystem;
  } catch { /* ignore */ }
  return "UTC";
}

/** Pure Intl-based current-time context for the user's timezone. */
export function buildHubBotCurrentTimeContext(
  timeZone: string,
  nowMs = Date.now(),
): {
  iso_utc: string;
  timezone: string;
  local_date: string;
  local_time: string;
  weekday: string;
  utc_offset: string;
  formatted: string;
} {
  const tz = normalizeOptionalIanaTimeZone(timeZone) || "UTC";
  const d = new Date(nowMs);
  const dateFmt = new Intl.DateTimeFormat("en-CA", {
    timeZone: tz,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
  const timeFmt = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    weekday: "short",
  });
  const parts = timeFmt.formatToParts(d);
  const part = (type: string): string =>
    parts.find((p) => p.type === type)?.value ?? "";
  const localDate = dateFmt.format(d);
  const localTime = `${part("hour")}:${part("minute")}`;
  const weekday = part("weekday");
  // Compute UTC offset (minutes) for the timezone at nowMs.
  const tzOffsetFmt = new Intl.DateTimeFormat("en-US", {
    timeZone: tz,
    timeZoneName: "longOffset",
  });
  const tzName = tzOffsetFmt.formatToParts(d).find((p) => p.type === "timeZoneName")?.value ?? "GMT+0";
  let utcOffset = "UTC+00:00";
  const offsetMatch = /^GMT([+-])(\d{1,2})(?::?(\d{2}))?$/.exec(tzName);
  if (offsetMatch) {
    const sign = offsetMatch[1] === "-" ? "-" : "+";
    const hh = offsetMatch[2].padStart(2, "0");
    const mm = (offsetMatch[3] ?? "00").padStart(2, "0");
    utcOffset = `UTC${sign}${hh}:${mm}`;
  }
  return {
    iso_utc: d.toISOString(),
    timezone: tz,
    local_date: localDate,
    local_time: localTime,
    weekday,
    utc_offset: utcOffset,
    formatted: `${weekday} ${localDate} ${localTime} (${utcOffset})`,
  };
}

// ---------------------------------------------------------------------------
// Reasoning effort (normalized levels + per-provider capability surface)
// ---------------------------------------------------------------------------

/** Normalized reasoning effort levels, cheapest first. `auto` = provider default. */
export type HubBotReasoningEffort =
  | "auto"
  | "off"
  | "minimal"
  | "low"
  | "medium"
  | "high"
  | "xhigh"
  | "max";

export const HUBBOT_REASONING_EFFORT_LEVELS: readonly HubBotReasoningEffort[] = Object.freeze([
  "auto",
  "off",
  "minimal",
  "low",
  "medium",
  "high",
  "xhigh",
  "max",
]);

/** One reasoning capability entry (active model or a provider family reference). */
export interface HubBotReasoningCapability {
  /** Whether this provider+model accepts an explicit reasoning field. */
  supported: boolean;
  /** Normalized levels the model family accepts (`["auto"]` = knob only). */
  levels: string[];
  /** Wire mechanism the engine uses ("none"/"cli_native" = not applicable). */
  mechanism: string;
  /** Optional guidance note (emitted for `cli_native` providers). */
  note?: string;
  /** Per-model preset levels for this provider entry (always arrays). */
  by_model?: Record<string, string[]>;
}

/** Capability surface returned by `GET /api/hubbot/config`. */
export interface HubBotReasoningCapabilities extends HubBotReasoningCapability {
  /** Per-model preset levels for the active provider (always arrays). */
  by_model: Record<string, string[]>;
  by_provider: Record<string, HubBotReasoningCapability>;
}

const HUBBOT_REASONING_MECHANISM_ANTHROPIC = "anthropic_thinking_budget";
const HUBBOT_REASONING_MECHANISM_OPENAI = "openai_reasoning_effort";
const HUBBOT_REASONING_MECHANISM_GEMINI = "gemini_thinking_budget";
const HUBBOT_REASONING_MECHANISM_NONE = "none";
const HUBBOT_REASONING_MECHANISM_CLI = "cli_native";
const HUBBOT_REASONING_CLI_NATIVE_NOTE =
  "Vendor CLI manages reasoning natively (explicit reasoning_effort is not forwarded over CLI; use ocx-proxy for wire-level reasoning_effort control).";

/** Canonical normalized levels per provider family (engine wire mappings match these). */
const HUBBOT_REASONING_FAMILY_LEVELS: Record<string, readonly string[]> = {
  // Anthropic Messages `thinking` (budget_tokens); DeepSeek via Anthropic-compat shares it.
  anthropic: ["auto", "off", "low", "medium", "high", "max"],
  // OpenAI chat-completions `reasoning_effort`.
  openai: ["auto", "off", "low", "medium", "high", "xhigh"],
  // Codex-style HTTP gateways (ocx-proxy) speak the same OpenAI wire; CLI subscriptions use cli_native.
  codex: ["auto", "off", "low", "medium", "high", "xhigh"],
  // OpenCode Zen is OpenAI-compatible chat completions too.
  opencode: ["auto", "off", "low", "medium", "high", "xhigh"],
  // Gemini thinkingConfig budget levels.
  google: ["auto", "off", "minimal", "low", "medium", "high"],
  // Custom OpenAI-compatible gateways: unknown wire, knob-only.
  custom: ["auto"],
};

/** Provider-id family buckets used by `by_provider` and the active lookup. */
function reasoningFamilyForProvider(providerId: string): string | null {
  switch (normalizeHubBotProviderId(providerId)) {
    case "anthropic":
    case "anthropic-compat":
      return "anthropic";
    case "opencode":
      return "opencode";
    case "gemini":
      return "google";
    case "ocx-proxy":
      return "codex";
    case "ollama":
    case "openai-compat":
      return "custom";
    case "openai":
    case "zai":
    case "zhipu-bigmodel":
    case "xai":
    case "deepseek":
    case "moonshot":
    case "kimi-coding":
    case "qwen-cloud":
    case "minimax":
    case "groq":
    case "cerebras":
    case "openrouter":
    case "oauth-bearer":
      return "openai";
    default:
      return null;
  }
}

/** Known legacy model ids that accept no explicit reasoning field at all. */
const LEGACY_NON_REASONING_MODEL_RE =
  /^(gpt-4o|gpt-4\.1|gpt-4-turbo|gpt-3\.5|chatgpt-4o|claude-2|claude-instant|claude-3-haiku|claude-3-sonnet|claude-3-opus|claude-3[.-]5|gemini-1\.|gemini-2\.0|deepseek-chat|deepseek-v3|llama-3\.)/i;

function isLegacyNonReasoningModel(model: string): boolean {
  return LEGACY_NON_REASONING_MODEL_RE.test(model.trim().toLowerCase());
}

/** Model-aware reasoning preset resolved for one provider + model pair. */
export interface HubBotModelReasoningPreset {
  supported: boolean;
  levels: string[];
}

const HUBBOT_REASONING_UNSUPPORTED_PRESET: HubBotModelReasoningPreset = {
  supported: false,
  levels: ["auto"],
};

/** Ollama exposes one flat supported set regardless of the underlying model. */
const HUBBOT_OLLAMA_REASONING_LEVELS = ["auto", "off", "low", "medium", "high"] as const;

/** OpenCode Zen free-tier per-model reasoning map (no `max` anywhere). */
const HUBBOT_OPENCODE_FREE_MODEL_LEVELS: Readonly<Record<string, readonly string[]>> = Object.freeze({
  "glm-5.3-flash-free": ["auto", "low", "high"],
  "deepseek-v4.1-flash-free": ["auto", "low", "high"],
  "beam-free": ["auto", "low", "medium", "high", "xhigh"],
  "flint-40b-free": ["auto", "low", "medium", "high", "xhigh"],
  "minimax-m3.1-flash-free": ["auto", "low", "medium", "high", "xhigh"],
  "inkling-2-small-free": ["auto", "off", "minimal", "low", "medium", "high"],
  "nemotron-3.5-super-vl-free": ["auto", "off", "minimal", "low", "medium", "high", "xhigh"],
  "big-pickle": ["auto", "medium"],
  "iceman-free": ["auto", "medium"],
  "longcat-2.5-free": ["auto", "medium"],
  "mimo-v2.6-flash-free": ["auto", "medium"],
  "nemotron-3.5-lightning-free": ["auto", "medium"],
});

/**
 * Resolve the canonical reasoning preset for one provider + model pair.
 *
 * Strict order: provider validity -> model normalization -> legacy
 * non-reasoning families -> Ollama flat set -> OpenCode free-model exception
 * map -> anchored model-family presets -> provider family fallback. Anthropic
 * wire providers keep `max`; every OpenAI-compatible gateway omits it.
 */
export function resolveHubBotModelReasoningPreset(
  rawProvider: string,
  rawModel: string,
): HubBotModelReasoningPreset {
  // 1) Normalize/resolve the provider FIRST; invalid/knob-only providers never
  // trust model patterns (vendor CLIs negotiate reasoning themselves).
  const provider = normalizeHubBotProviderId(rawProvider);
  const spec = getHubBotProvider(provider);
  if (
    provider === "none"
    || !spec
    || provider === "openai-compat"
    || spec.api_style === "cli"
  ) {
    return { ...HUBBOT_REASONING_UNSUPPORTED_PRESET, levels: ["auto"] };
  }
  // 2) Normalize the model id and strip vendor prefixes like `openai/`.
  const lower = (rawModel ?? "").trim().toLowerCase();
  const baseModel = lower.includes("/") ? lower.slice(lower.lastIndexOf("/") + 1) : lower;
  // 3) Legacy non-reasoning families never advertise explicit reasoning.
  if (isLegacyNonReasoningModel(baseModel)) {
    return { ...HUBBOT_REASONING_UNSUPPORTED_PRESET, levels: ["auto"] };
  }
  // 4) Ollama keeps a flat supported set right after the legacy check so it
  // never advertises `xhigh` for gpt-5/deepseek-v4 models.
  if (provider === "ollama") {
    return { supported: true, levels: [...HUBBOT_OLLAMA_REASONING_LEVELS] };
  }
  // 5) OpenCode Zen free models use an explicit exception map.
  if (provider === "opencode") {
    const freeLevels = HUBBOT_OPENCODE_FREE_MODEL_LEVELS[lower]
      ?? HUBBOT_OPENCODE_FREE_MODEL_LEVELS[baseModel];
    if (freeLevels) return { supported: true, levels: [...freeLevels] };
  }
  const anthropicWire = provider === "anthropic"
    || provider === "anthropic-compat"
    || spec.api_style === "anthropic";
  // 6) Anchored model-family presets on the normalized base model.
  if (/^claude-haiku-5[.-]5/.test(baseModel)) {
    return { supported: true, levels: ["auto", "medium"] };
  }
  if (/^claude-(?:opus|sonnet|haiku|fable)-(?:5|4[.-][6-9])/.test(baseModel)) {
    return {
      supported: true,
      levels: anthropicWire
        ? ["auto", "off", "low", "medium", "high", "xhigh", "max"]
        : ["auto", "off", "low", "medium", "high", "xhigh"],
    };
  }
  if (/^claude-(?:3[.-]7|(?:opus|sonnet|haiku)-4(?:[.-][0-5])?(?:-|$))/.test(baseModel)) {
    return {
      supported: true,
      levels: anthropicWire
        ? ["auto", "off", "low", "medium", "high", "max"]
        : ["auto", "off", "low", "medium", "high"],
    };
  }
  if (/^gpt-(?:5\.6|6|5)/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "minimal", "low", "medium", "high", "xhigh"] };
  }
  if (/^o[134](?:-|$)/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "low", "medium", "high"] };
  }
  if (/^gemini-(?:2\.5|3|4).*pro/.test(baseModel)) {
    return { supported: true, levels: ["auto", "low", "medium", "high"] };
  }
  if (/^gemini-(?:2\.5|3|4)/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "minimal", "low", "medium", "high"] };
  }
  if (/^glm-(?:4\.5|5)/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "low", "medium", "high"] };
  }
  if (/^deepseek-r1/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off"] };
  }
  if (/^deepseek-v4/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "low", "medium", "high", "xhigh"] };
  }
  if (/^grok-4/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "low", "medium", "high"] };
  }
  if (/^jev-1\.14/.test(baseModel)) {
    return { supported: true, levels: ["auto", "off", "low", "medium", "high"] };
  }
  // 7) Fallback: provider family default (Anthropic wire keeps `max` only).
  const family = reasoningFamilyForProvider(provider);
  const familyLevels = family ? HUBBOT_REASONING_FAMILY_LEVELS[family] : null;
  if (!family || !familyLevels || family === "custom") {
    return { ...HUBBOT_REASONING_UNSUPPORTED_PRESET, levels: ["auto"] };
  }
  const levels = [...familyLevels].filter((level) => anthropicWire || level !== "max");
  if (!levels.length) return { ...HUBBOT_REASONING_UNSUPPORTED_PRESET, levels: ["auto"] };
  return { supported: levels.some((level) => level !== "auto"), levels };
}

/** Wire mechanism for one provider id (used by the capability surface). */
function reasoningMechanismForProvider(providerRaw: string): string {
  const provider = normalizeHubBotProviderId(providerRaw);
  const spec = getHubBotProvider(provider);
  if (!spec || provider === "none" || provider === "openai-compat") {
    return HUBBOT_REASONING_MECHANISM_NONE;
  }
  if (spec.api_style === "cli") return HUBBOT_REASONING_MECHANISM_CLI;
  if (spec.api_style === "anthropic") return HUBBOT_REASONING_MECHANISM_ANTHROPIC;
  if (spec.api_style === "gemini") return HUBBOT_REASONING_MECHANISM_GEMINI;
  if (spec.api_style === "openai") return HUBBOT_REASONING_MECHANISM_OPENAI;
  return HUBBOT_REASONING_MECHANISM_NONE;
}

/** Canonical preset/catalog model ids populated into every `by_model` map. */
const HUBBOT_REASONING_PRESET_MODEL_IDS: readonly string[] = Object.freeze([
  "claude-haiku-5-5",
  "claude-haiku-5.5",
  "claude-opus-5-6",
  "claude-sonnet-5",
  "claude-opus-4-6",
  "claude-opus-4-5",
  "claude-sonnet-4-5",
  "claude-sonnet-4",
  "claude-opus-4",
  "claude-3-7-sonnet",
  "claude-3.7-sonnet",
  "claude-3-5-sonnet",
  "claude-3.5-sonnet",
  "anthropic/claude-opus-5-6",
  "gpt-5",
  "gpt-5.6",
  "gpt-6",
  "gpt-5-codex",
  "gpt-4.1-mini",
  "gpt-4o-mini",
  "openai/gpt-4.1-mini",
  "o1",
  "o3",
  "o4-mini",
  "gemini-2.5-pro",
  "gemini-2.5-flash",
  "gemini-2.5-flash-lite",
  "gemini-3-pro",
  "gemini-3-flash",
  "gemini-4-pro",
  "google/gemini-2.5-pro",
  "google/gemini-2.5-flash",
  "glm-5.3",
  "glm-5.3-flash",
  "glm-5.3-flash-free",
  "glm-4.5",
  "deepseek-v4.1-flash-free",
  "deepseek-v4",
  "deepseek-r1",
  "deepseek-chat",
  "grok-4",
  "jev-1.14",
  "beam-free",
  "flint-40b-free",
  "minimax-m3.1-flash-free",
  "inkling-2-small-free",
  "nemotron-3.5-super-vl-free",
  "big-pickle",
  "iceman-free",
  "longcat-2.5-free",
  "mimo-v2.6-flash-free",
  "nemotron-3.5-lightning-free",
  "llama3.1",
  "llama3.2",
  "llama-3.3-70b-versatile",
  "kimi-k2",
  "kimi-for-coding",
  "qwen3-coder-plus",
  "MiniMax-M1",
]);

function hubBotReasoningByModelFor(
  provider: string,
  extraModels: readonly string[],
): Record<string, string[]> {
  const ids = new Set<string>();
  const spec = getHubBotProvider(provider);
  if (spec) {
    if (spec.default_model) ids.add(spec.default_model);
    for (const model of spec.models ?? []) if (model) ids.add(model);
  }
  for (const id of HUBBOT_REASONING_PRESET_MODEL_IDS) ids.add(id);
  for (const model of extraModels) {
    const trimmed = asTrimmedString(model);
    if (trimmed) ids.add(trimmed);
  }
  const by_model: Record<string, string[]> = {};
  for (const id of ids) {
    by_model[id] = [...resolveHubBotModelReasoningPreset(provider, id).levels];
  }
  return by_model;
}

/** Never throws: unknown/empty values return null so callers decide the fallback. */
export function normalizeHubBotReasoningEffort(value: unknown): HubBotReasoningEffort | null {
  const raw = typeof value === "string" ? value.trim().toLowerCase() : "";
  return (HUBBOT_REASONING_EFFORT_LEVELS as readonly string[]).includes(raw)
    ? (raw as HubBotReasoningEffort)
    : null;
}

/**
 * Reasoning capability surface for one provider+model pair. The hub stays the
 * SSOT: Web & Mobile render this instead of hardcoding model knowledge, and
 * the Rust engine's wire mappings (`thinking` budget / `reasoning_effort`)
 * are the mechanisms named here.
 */
export function hubBotReasoningCapability(
  provider: string,
  model: string,
  extraModels: readonly string[] = [],
): HubBotReasoningCapabilities {
  const by_provider: Record<string, HubBotReasoningCapability> = {
    anthropic: {
      supported: true,
      levels: [...HUBBOT_REASONING_FAMILY_LEVELS.anthropic],
      mechanism: HUBBOT_REASONING_MECHANISM_ANTHROPIC,
    },
    openai: {
      supported: true,
      levels: [...HUBBOT_REASONING_FAMILY_LEVELS.openai],
      mechanism: HUBBOT_REASONING_MECHANISM_OPENAI,
    },
    codex: {
      supported: true,
      levels: [...HUBBOT_REASONING_FAMILY_LEVELS.codex],
      mechanism: HUBBOT_REASONING_MECHANISM_OPENAI,
    },
    opencode: {
      supported: true,
      levels: [...HUBBOT_REASONING_FAMILY_LEVELS.opencode],
      mechanism: HUBBOT_REASONING_MECHANISM_OPENAI,
    },
    google: {
      supported: true,
      levels: [...HUBBOT_REASONING_FAMILY_LEVELS.google],
      mechanism: HUBBOT_REASONING_MECHANISM_GEMINI,
    },
    // Custom OpenAI-compatible gateways have an unknown wire; the engine keeps
    // them knob-only instead of guessing a reasoning field they may reject.
    custom: {
      supported: false,
      levels: [...HUBBOT_REASONING_FAMILY_LEVELS.custom],
      mechanism: HUBBOT_REASONING_MECHANISM_NONE,
    },
  };
  const extra = (extraModels ?? []).map((item) => asTrimmedString(item)).filter(Boolean);
  // Every catalog provider id gets its own entry. When the id overlaps a
  // family key (openai/anthropic/opencode), merge `by_model` onto the existing
  // family entry instead of overwriting its `levels`/`mechanism`.
  for (const spec of HUBBOT_PROVIDERS) {
    const id = spec.id;
    const by_model = hubBotReasoningByModelFor(id, extra);
    const existing = by_provider[id];
    if (existing) {
      existing.by_model = by_model;
    } else {
      const preset = resolveHubBotModelReasoningPreset(id, spec.default_model);
      const mechanism = reasoningMechanismForProvider(id);
      by_provider[id] = {
        supported: preset.supported,
        levels: [...preset.levels],
        mechanism,
        ...(mechanism === HUBBOT_REASONING_MECHANISM_CLI ? { note: HUBBOT_REASONING_CLI_NATIVE_NOTE } : {}),
        by_model,
      };
    }
  }
  // Family-only buckets (google/codex/custom) still carry a by_model map.
  for (const [key, entry] of Object.entries(by_provider)) {
    if (!entry.by_model) {
      const familyProvider = key === "google"
        ? "gemini"
        : key === "codex"
          ? "ocx-proxy"
          : key === "custom" ? "openai-compat" : key;
      entry.by_model = hubBotReasoningByModelFor(familyProvider, extra);
    }
  }
  const preset = resolveHubBotModelReasoningPreset(provider, model);
  const normalizedProvider = normalizeHubBotProviderId(provider);
  const mechanism = reasoningMechanismForProvider(provider);
  const by_model = hubBotReasoningByModelFor(normalizedProvider, extra);
  const trimmedModel = asTrimmedString(model);
  if (trimmedModel) by_model[trimmedModel] = [...preset.levels];
  return {
    supported: preset.supported,
    levels: [...preset.levels],
    mechanism,
    ...(mechanism === HUBBOT_REASONING_MECHANISM_CLI ? { note: HUBBOT_REASONING_CLI_NATIVE_NOTE } : {}),
    by_model,
    by_provider,
  };
}

export function hubBotReasoningCapabilitiesFor(
  provider: string,
  model: string,
  extraModels: readonly string[] = [],
): HubBotReasoningCapabilities {
  return hubBotReasoningCapability(provider, model, extraModels);
}

function loadHubBotConfigInternal(
  host: HubBotSettingStore,
  opts: { applyEnv: boolean; hydrate: boolean },
): HubBotConfig {
  const env: Record<string, string | undefined> = opts.applyEnv ? process.env : {};
  const stored = readStoredConfig(host);
  for (const secret of storedHubBotSecretValues(stored)) HUBBOT_CONFIG_KNOWN_SECRETS.add(secret);
  const vault = normalizeStoredProviderCredentials(stored.provider_credentials);
  const storedCreds = hubBotCredentialStoreFor(host).read().providers;
  const provider = normalizeHubBotProviderId(
    asTrimmedString(stored.provider ?? env.HUBBOT_PROVIDER, "none") || "none",
  );
  const spec = getHubBotProvider(provider);
  const authType = normalizeAuthType(stored.auth_type)
    ?? normalizeAuthType(env.HUBBOT_AUTH_TYPE)
    ?? spec?.auth_type
    ?? "none";
  const defaultBase = spec?.default_base_url ?? "";
  const defaultModel = spec?.default_model ?? "";
  const cred = storedCreds[provider] ?? {};
  const oauthToken = asTrimmedString(
    cred.oauth_token ?? (provider === "oauth-bearer" ? env.HUBBOT_OAUTH_TOKEN : ""),
  );
  const oauthRefreshToken = asTrimmedString(
    cred.oauth_refresh_token ?? (provider === "oauth-bearer" ? env.HUBBOT_OAUTH_REFRESH_TOKEN : ""),
  );
  let flatFallback: HubBotFallbackModelConfig = {
    provider: normalizeHubBotFallbackProvider(stored.fallback_provider),
    model: asTrimmedString(stored.fallback_model).slice(0, 120),
    base_url: normalizeHubBotBaseUrl(asTrimmedString(stored.fallback_base_url)),
    api_key: asTrimmedString(stored.fallback_api_key),
    credential_mode: legacyHubBotCredentialMode(stored.fallback_credential_mode, stored.fallback_api_key),
  };
  // Bidirectional compatibility: a stored chain backfills empty flat fields,
  // and a legacy flat-only tier is surfaced as a 1-entry chain.
  let fallbackModels = normalizeHubBotFallbackModels(stored.fallback_models).map((entry) => ({
    ...entry,
    credential_mode: legacyHubBotCredentialMode(entry.credential_mode, entry.api_key),
  }));
  if (fallbackModels.length) {
    if (flatFallback.provider === "none") flatFallback = { ...fallbackModels[0] };
  } else if (flatFallback.provider !== "none") {
    fallbackModels = normalizeHubBotFallbackModels([flatFallback]).map((entry) => ({
      ...entry,
      credential_mode: legacyHubBotCredentialMode(entry.credential_mode, entry.api_key),
    }));
  }
  // A disabled Frontier slot never surfaces stale model/base/key material.
  const frontierProvider = normalizeHubBotFallbackProvider(stored.frontier_provider);
  const frontierEnabled = frontierProvider !== "none";
  const frontierMode: HubBotCredentialMode = frontierEnabled
    ? legacyHubBotCredentialMode(stored.frontier_credential_mode, stored.frontier_api_key)
    : "none";
  const baseUrl = normalizeHubBotBaseUrl(asTrimmedString(stored.base_url ?? env.HUBBOT_BASE_URL, defaultBase));
  const envBaseUrl = normalizeHubBotBaseUrl(asTrimmedString(env.HUBBOT_BASE_URL));
  const envProviderPresent = asTrimmedString(env.HUBBOT_PROVIDER) !== "";
  const envProvider = envProviderPresent ? normalizeHubBotProviderId(env.HUBBOT_PROVIDER) : "";
  // env.HUBBOT_API_KEY is a credential for the endpoint env.HUBBOT_BASE_URL
  // names. For a custom `openai-compat` endpoint, never backfill that key
  // into a different (or cleared) base_url.
  const envApiKeyApplies = provider !== "openai-compat"
    ? true
    : Boolean(
      envBaseUrl
      && comparableHubBotBaseUrl(baseUrl) === comparableHubBotBaseUrl(envBaseUrl)
      && (!envProviderPresent || envProvider === "openai-compat")
    );
  const storedApiKey = asTrimmedString(stored.api_key);
  const apiKey = storedApiKey || (envApiKeyApplies ? asTrimmedString(env.HUBBOT_API_KEY) : "");
  const decisionProvider = normalizeDecisionProviderSlug(stored.decision_provider);
  const decisionBaseUrl = normalizeHubBotBaseUrl(asTrimmedString(stored.decision_base_url));
  const decisionMode: HubBotCredentialMode = decisionProvider !== "none"
    ? legacyHubBotCredentialMode(stored.decision_credential_mode, stored.decision_api_key)
    : "none";
  const loaded: HubBotConfig = {
    provider,
    auth_type: provider === "none" ? "none" : authType,
    model: asTrimmedString(stored.model ?? env.HUBBOT_MODEL, defaultModel),
    base_url: baseUrl,
    api_key: apiKey,
    oauth_token: oauthToken,
    oauth_refresh_token: oauthRefreshToken,
    oauth_refresh_url: asTrimmedString(stored.oauth_refresh_url ?? cred.oauth_refresh_url),
    confirm_before_action: stored.confirm_before_action !== false,
    action_autonomy: normalizeHubBotActionAutonomy(stored.action_autonomy),
    deploy_autonomy: normalizeHubBotDeployAutonomy(stored.deploy_autonomy),
    auto_welcome: stored.auto_welcome !== false,
    proactive_watchdog: stored.proactive_watchdog !== false,
    stall_threshold_minutes: clampStallThresholdMinutes(
      stored.stall_threshold_minutes ?? env.HUBBOT_STALL_THRESHOLD_MINUTES,
    ),
    system_prompt_extra: asTrimmedString(stored.system_prompt_extra).slice(0, 4000),
    user_timezone: normalizeOptionalIanaTimeZone(stored.user_timezone ?? env.HUBBOT_TIMEZONE),
    reasoning_effort:
      normalizeHubBotReasoningEffort(stored.reasoning_effort ?? env.HUBBOT_REASONING_EFFORT) ?? "auto",
    decision_mode: normalizeDecisionMode(stored.decision_mode),
    decision_provider: decisionProvider,
    decision_model: asTrimmedString(stored.decision_model).slice(0, 120),
    decision_base_url: decisionBaseUrl,
    decision_api_key: asTrimmedString(stored.decision_api_key),
    decision_credential_mode: decisionMode,
    decision_confidence_threshold: clampDecisionConfidenceThreshold(stored.decision_confidence_threshold),
    fallback_provider: flatFallback.provider,
    fallback_model: flatFallback.model,
    fallback_base_url: flatFallback.base_url,
    fallback_api_key: flatFallback.api_key,
    fallback_credential_mode: flatFallback.credential_mode ?? "none",
    fallback_models: fallbackModels,
    frontier_provider: frontierProvider,
    frontier_model: frontierEnabled ? asTrimmedString(stored.frontier_model).slice(0, 120) : "",
    frontier_base_url: frontierEnabled ? normalizeHubBotBaseUrl(asTrimmedString(stored.frontier_base_url)) : "",
    frontier_api_key: frontierEnabled ? asTrimmedString(stored.frontier_api_key) : "",
    frontier_credential_mode: frontierMode,
    frontier_reasoning_effort: frontierEnabled
      ? normalizeHubBotFrontierReasoningEffort(stored.frontier_reasoning_effort) ?? ""
      : "",
    web_search_provider: normalizeHubBotWebSearchProvider(stored.web_search_provider),
    firecrawl_api_key: asTrimmedString(stored.firecrawl_api_key),
    tavily_api_key: asTrimmedString(stored.tavily_api_key),
  };

  if (opts.hydrate) {
    // Read/use-time vault hydration: ONLY explicit inherit slots with an empty
    // stored key inherit the vault endpoint + key. Legacy slots default to
    // own/none, which guarantees zero cleared-key resurrection.
    if (frontierEnabled && loaded.frontier_credential_mode === "inherit" && !loaded.frontier_api_key) {
      const hydrated = hydrateHubBotInheritSlot(vault, frontierProvider, loaded.frontier_base_url);
      if (hydrated) {
        loaded.frontier_base_url = hydrated.baseUrl;
        loaded.frontier_api_key = hydrated.apiKey;
      }
    }
    if (loaded.fallback_provider !== "none" && loaded.fallback_credential_mode === "inherit" && !loaded.fallback_api_key) {
      const hydrated = hydrateHubBotInheritSlot(vault, loaded.fallback_provider, loaded.fallback_base_url);
      if (hydrated) {
        loaded.fallback_base_url = hydrated.baseUrl;
        loaded.fallback_api_key = hydrated.apiKey;
      }
    }
    loaded.fallback_models = loaded.fallback_models.map((entry) => {
      const mode = legacyHubBotCredentialMode(entry.credential_mode, entry.api_key);
      if (mode !== "inherit" || entry.api_key) return { ...entry, credential_mode: mode };
      const hydrated = hydrateHubBotInheritSlot(vault, entry.provider, entry.base_url);
      if (!hydrated) return { ...entry, credential_mode: mode };
      return { ...entry, credential_mode: mode, base_url: hydrated.baseUrl, api_key: hydrated.apiKey };
    });
    // Flat fallback mirrors the hydrated chain head when both target the same slot.
    const head = loaded.fallback_models[0];
    if (
      head
      && loaded.fallback_provider === head.provider
      && loaded.fallback_model === head.model
      && loaded.fallback_credential_mode === "inherit"
      && !loaded.fallback_api_key
      && head.api_key
    ) {
      loaded.fallback_base_url = head.base_url;
      loaded.fallback_api_key = head.api_key;
    }
    if (loaded.decision_provider !== "none" && loaded.decision_credential_mode === "inherit" && !loaded.decision_api_key) {
      const decisionSpec = getHubBotDecisionProvider(loaded.decision_provider);
      const entry = hubBotDecisionVaultEntry(
        vault,
        loaded.decision_provider,
        loaded.decision_base_url,
        decisionSpec?.default_base_url ?? "",
      );
      if (entry) {
        loaded.decision_api_key = asTrimmedString(entry.api_key);
        const vaultBase = normalizeHubBotBaseUrl(asTrimmedString(entry.base_url));
        if (!loaded.decision_base_url && vaultBase) loaded.decision_base_url = vaultBase;
      }
    }
  }
  HUBBOT_CONFIG_VAULT.set(loaded, vault);
  return loaded;
}

export function loadHubBotConfig(host: HubBotSettingStore): HubBotConfig {
  return loadHubBotConfigInternal(host, { applyEnv: true, hydrate: true });
}

export function saveHubBotConfig(host: HubBotSettingStore, patch: Omit<Partial<HubBotConfig>, "fallback_models"> & {
  clear_api_key?: boolean;
  clear_oauth_token?: boolean;
  clear_decision_api_key?: boolean;
  clear_fallback_api_key?: boolean;
  clear_frontier_api_key?: boolean;
  clear_firecrawl_api_key?: boolean;
  clear_tavily_api_key?: boolean;
  /** When supplied, replaces the whole ordered chain (flat fields mirror entry [0]). */
  fallback_models?: HubBotFallbackModelPatch[];
}): HubBotConfig {
  // RAW stored config only: never hydrate vault/env keys into stored fields.
  const storedRaw = readStoredConfig(host);
  const currentRaw = loadHubBotConfigInternal(host, { applyEnv: false, hydrate: false });
  const patchedPrimaryProvider = typeof patch.provider === "string";
  const patchedPrimaryAuthType = typeof patch.auth_type === "string";
  const patchedPrimaryModel = typeof patch.model === "string";
  const patchedPrimaryBaseUrl = typeof patch.base_url === "string";
  const storedProviderPresent = asTrimmedString(storedRaw.provider) !== "";
  const storedAuthTypePresent = normalizeAuthType(storedRaw.auth_type) !== null;
  const storedModelPresent = asTrimmedString(storedRaw.model) !== "";
  const storedBaseUrlPresent = normalizeHubBotBaseUrl(asTrimmedString(storedRaw.base_url)) !== "";
  // Env-only primary hub: seed the working config with the env-resolved
  // provider/model/base_url so an unrelated save never materializes
  // `provider: "none"` / `model: ""`. The env API key is NEVER copied into
  // the working config, the primary api_key, or any slot.
  let envInheritedFromEnv = false;
  let current = currentRaw;
  const envResolved = loadHubBotConfigInternal(host, { applyEnv: true, hydrate: false });
  if (!storedProviderPresent && !patchedPrimaryProvider) {
    if (envResolved.provider !== "none") {
      envInheritedFromEnv = true;
      current = {
        ...currentRaw,
        provider: envResolved.provider,
        auth_type: envResolved.auth_type,
        model: envResolved.model,
        base_url: envResolved.base_url,
      };
    }
  }
  // Non-secret env-backed defaults stay effective on the working/returned
  // config even on an unrelated save. They are only persisted when already
  // stored or explicitly patched below (env API keys are never copied).
  current = {
    ...current,
    stall_threshold_minutes: envResolved.stall_threshold_minutes,
    user_timezone: envResolved.user_timezone,
    reasoning_effort: envResolved.reasoning_effort,
  };
  // Only persist primary fields this save can claim: previously stored, or
  // explicitly part of the patch. An unrelated save on an env-only hub writes
  // neither provider/auth_type nor model/base_url into storage.
  const persistPrimaryProvider = patchedPrimaryProvider || storedProviderPresent;
  const persistPrimaryAuthType = persistPrimaryProvider || patchedPrimaryAuthType || storedAuthTypePresent;
  const persistPrimaryModel = persistPrimaryProvider || patchedPrimaryModel || storedModelPresent;
  const persistPrimaryBaseUrl = persistPrimaryProvider || patchedPrimaryBaseUrl || storedBaseUrlPresent;
  // Env-backed knobs follow the same claim rule: an unrelated save must not
  // materialize env/default values that would shadow the env on later loads.
  const persistStallThreshold = patch.stall_threshold_minutes !== undefined
    || storedRaw.stall_threshold_minutes !== undefined;
  const persistUserTimezone = typeof patch.user_timezone === "string"
    || storedRaw.user_timezone !== undefined;
  let persistReasoningEffort = typeof patch.reasoning_effort === "string"
    || asTrimmedString(storedRaw.reasoning_effort) !== "";
  const vault = normalizeStoredProviderCredentials(storedRaw.provider_credentials);
  // First-save migration: seed the legacy single-provider key into the vault
  // before any mutation so switching away and back never loses it.
  const legacyVaultProvider = normalizeHubBotProviderId(asTrimmedString(storedRaw.provider ?? "none"));
  const legacyVaultKey = asTrimmedString(storedRaw.api_key);
  if (legacyVaultKey && legacyVaultProvider !== "none") {
    const existingVault = vault[legacyVaultProvider];
    if (!existingVault?.api_key) {
      vault[legacyVaultProvider] = {
        ...(existingVault ?? {}),
        api_key: legacyVaultKey,
        base_url: normalizeHubBotBaseUrl(asTrimmedString(storedRaw.base_url) || current.base_url),
        model: asTrimmedString(storedRaw.model || current.model).slice(0, 120),
      };
    }
  }
  const patchRecord = patch as Record<string, unknown>;
  const touchesFrontierSlot = [
    "frontier_provider",
    "frontier_model",
    "frontier_base_url",
    "frontier_api_key",
    "frontier_credential_mode",
    "clear_frontier_api_key",
    "frontier_reasoning_effort",
  ].some((key) => patchRecord[key] !== undefined);
  const touchesFallbackSlot = [
    "fallback_provider",
    "fallback_model",
    "fallback_base_url",
    "fallback_api_key",
    "fallback_credential_mode",
    "clear_fallback_api_key",
    "fallback_models",
  ].some((key) => patchRecord[key] !== undefined);
  const readCredentialMode = (field: string, raw: unknown): HubBotCredentialMode | undefined => {
    if (raw === undefined) return undefined;
    const mode = normalizeHubBotCredentialMode(raw);
    if (!mode) throw new RequestValidationError(`${field} must be one of inherit, own, none`);
    return mode;
  };
  const requestedFrontierMode = readCredentialMode("frontier_credential_mode", patchRecord.frontier_credential_mode);
  const requestedFallbackMode = readCredentialMode("fallback_credential_mode", patchRecord.fallback_credential_mode);
  const requestedDecisionMode = readCredentialMode("decision_credential_mode", patchRecord.decision_credential_mode);
  const next: HubBotConfig = {
    ...current,
    ...(typeof patch.provider === "string" ? { provider: normalizeHubBotProviderId(patch.provider) } : {}),
    ...(typeof patch.auth_type === "string" ? { auth_type: patch.auth_type } : {}),
    ...(typeof patch.model === "string" ? { model: patch.model.trim() } : {}),
    ...(typeof patch.base_url === "string" ? { base_url: normalizeHubBotBaseUrl(patch.base_url) } : {}),
    ...(typeof patch.oauth_refresh_url === "string" ? { oauth_refresh_url: patch.oauth_refresh_url.trim() } : {}),
    ...(typeof patch.confirm_before_action === "boolean" ? { confirm_before_action: patch.confirm_before_action } : {}),
    ...(patch.action_autonomy !== undefined ? { action_autonomy: normalizeHubBotActionAutonomy(patch.action_autonomy) } : {}),
    ...(patch.deploy_autonomy !== undefined ? { deploy_autonomy: normalizeHubBotDeployAutonomy(patch.deploy_autonomy) } : {}),
    ...(typeof patch.auto_welcome === "boolean" ? { auto_welcome: patch.auto_welcome } : {}),
    ...(typeof patch.proactive_watchdog === "boolean" ? { proactive_watchdog: patch.proactive_watchdog } : {}),
    ...(patch.stall_threshold_minutes !== undefined
      ? { stall_threshold_minutes: clampStallThresholdMinutes(patch.stall_threshold_minutes) }
      : {}),
    ...(typeof patch.system_prompt_extra === "string"
      ? { system_prompt_extra: patch.system_prompt_extra.trim().slice(0, 4000) }
      : {}),
    // Additive user IANA timezone ("" resets to auto).
    ...(typeof patch.user_timezone === "string"
      ? { user_timezone: normalizeOptionalIanaTimeZone(patch.user_timezone) }
      : {}),
    // Additive reasoning effort knob (unknown values normalize safely to auto).
    ...(patch.reasoning_effort !== undefined
      ? { reasoning_effort: normalizeHubBotReasoningEffort(patch.reasoning_effort) ?? "auto" }
      : {}),
    // Additive 2-tier decision model fields (independent of the main brain).
    ...(patch.decision_mode !== undefined ? { decision_mode: normalizeDecisionMode(patch.decision_mode) } : {}),
    ...(typeof patch.decision_provider === "string"
      ? { decision_provider: normalizeDecisionProviderSlug(patch.decision_provider) }
      : {}),
    ...(typeof patch.decision_model === "string" ? { decision_model: patch.decision_model.trim().slice(0, 120) } : {}),
    ...(typeof patch.decision_base_url === "string"
      ? { decision_base_url: normalizeHubBotBaseUrl(patch.decision_base_url) }
      : {}),
    ...(patch.decision_confidence_threshold !== undefined
      ? { decision_confidence_threshold: clampDecisionConfidenceThreshold(patch.decision_confidence_threshold) }
      : {}),
    // Additive automatic-failover tier fields (independent of the main brain
    // and of the decision classifier).
    ...(patch.fallback_provider !== undefined
      ? { fallback_provider: normalizeHubBotFallbackProvider(patch.fallback_provider) }
      : {}),
    ...(typeof patch.fallback_model === "string"
      ? { fallback_model: patch.fallback_model.trim().slice(0, 120) }
      : {}),
    ...(typeof patch.fallback_base_url === "string"
      ? { fallback_base_url: normalizeHubBotBaseUrl(patch.fallback_base_url) }
      : {}),
    // Additive Frontier (심화) slot fields (independent of every other tier).
    ...(patch.frontier_provider !== undefined
      ? { frontier_provider: normalizeHubBotFallbackProvider(patch.frontier_provider) }
      : {}),
    ...(typeof patch.frontier_model === "string"
      ? { frontier_model: patch.frontier_model.trim().slice(0, 120) }
      : {}),
    ...(typeof patch.frontier_base_url === "string"
      ? { frontier_base_url: normalizeHubBotBaseUrl(patch.frontier_base_url) }
      : {}),
    ...(patch.frontier_reasoning_effort !== undefined
      ? { frontier_reasoning_effort: normalizeHubBotFrontierReasoningEffort(patch.frontier_reasoning_effort) ?? "" }
      : {}),
    // Additive built-in web search provider (unknown values normalize to firecrawl).
    ...(patch.web_search_provider !== undefined
      ? { web_search_provider: normalizeHubBotWebSearchProvider(patch.web_search_provider) }
      : {}),
  };
  // Every credential slot resolves its endpoint through ONE precedence on BOTH
  // sides of a comparison: explicit -> catalog default. The vault endpoint is
  // consulted only for an active provider switch whose incoming `base_url` was
  // omitted, so a legacy blank stored slot never inherits another tier's URL.
  const slotBaseUrl = (provider: string, candidate: string, useVaultBaseUrl = false): string =>
    canonicalHubBotSlotBaseUrl(vault, provider, candidate, useVaultBaseUrl);
  const inheritVaultBaseFor = (provider: string): string => {
    const entry = hubBotVaultEntryFor(vault, provider);
    if (!entry || !asTrimmedString(entry.api_key)) return "";
    return normalizeHubBotBaseUrl(asTrimmedString(entry.base_url))
      || normalizeHubBotBaseUrl(getHubBotProvider(normalizeHubBotProviderId(provider))?.default_base_url ?? "");
  };
  // Web search keys are write-only: a blank value keeps the stored key, and only
  // the explicit clear flag wipes it.
  if (typeof patch.firecrawl_api_key === "string" && patch.firecrawl_api_key.trim()) {
    next.firecrawl_api_key = patch.firecrawl_api_key.trim();
  }
  if (patch.clear_firecrawl_api_key) next.firecrawl_api_key = "";
  if (typeof patch.tavily_api_key === "string" && patch.tavily_api_key.trim()) {
    next.tavily_api_key = patch.tavily_api_key.trim();
  }
  if (patch.clear_tavily_api_key) next.tavily_api_key = "";
  const explicitDecisionKey = typeof patch.decision_api_key === "string" ? patch.decision_api_key.trim() : "";
  const requestedDecisionProvider = typeof patch.decision_provider === "string"
    ? normalizeDecisionProviderSlug(patch.decision_provider)
    : "";
  const decisionProviderChanged = Boolean(requestedDecisionProvider)
    && requestedDecisionProvider !== current.decision_provider;
  const decisionBaseUrlProvided = typeof patch.decision_base_url === "string";
  if (next.decision_provider === "none") {
    // A disabled decision tier keeps no stale model/base/key material.
    next.decision_provider = "none";
    next.decision_model = "";
    next.decision_base_url = "";
    next.decision_api_key = "";
    next.decision_credential_mode = "none";
  } else {
    let decisionMode = current.decision_credential_mode;
    // Backward compatibility: enabling a previously disabled slot without an
    // explicit mode follows the provider vault (legacy UI behavior).
    if (
      decisionProviderChanged
      && current.decision_provider === "none"
      && requestedDecisionMode === undefined
      && !explicitDecisionKey
      && !patch.clear_decision_api_key
      && !decisionBaseUrlProvided
    ) {
      decisionMode = "inherit";
    }
    if (explicitDecisionKey) {
      next.decision_api_key = explicitDecisionKey;
      decisionMode = "own";
    } else if (patch.clear_decision_api_key) {
      next.decision_api_key = "";
      decisionMode = "none";
    } else if (requestedDecisionMode !== undefined) {
      decisionMode = requestedDecisionMode;
    }
    if (decisionMode === "inherit" && !explicitDecisionKey) next.decision_api_key = "";
    if (decisionMode === "none" && !explicitDecisionKey) next.decision_api_key = "";
    // Switching provider/endpoint never forwards the previous key.
    if (!explicitDecisionKey) {
      if (decisionProviderChanged) next.decision_api_key = "";
      if (
        comparableHubBotBaseUrl(next.decision_base_url) !== comparableHubBotBaseUrl(current.decision_base_url)
      ) {
        next.decision_api_key = "";
      }
    }
    if (decisionMode === "inherit" && !decisionBaseUrlProvided) {
      const changedToInherit = requestedDecisionMode === "inherit"
        || decisionProviderChanged
        || !current.decision_base_url;
      if (changedToInherit) {
        const vaultProvider = hubBotDecisionVaultProvider(next.decision_provider);
        const vaultBase = vaultProvider ? inheritVaultBaseFor(vaultProvider) : "";
        if (vaultBase) next.decision_base_url = vaultBase;
      }
    }
    next.decision_credential_mode = decisionMode;
  }
  const explicitFallbackKey = typeof patch.fallback_api_key === "string" ? patch.fallback_api_key.trim() : "";
  const requestedFallbackProvider = patch.fallback_provider !== undefined
    ? normalizeHubBotFallbackProvider(patch.fallback_provider)
    : "";
  const fallbackProviderChanged = Boolean(requestedFallbackProvider)
    && requestedFallbackProvider !== current.fallback_provider;
  const fallbackBaseUrlProvided = typeof patch.fallback_base_url === "string";
  if (next.fallback_provider === "none") {
    // A disabled fallback tier keeps no stale model/base/key material.
    next.fallback_provider = "none";
    next.fallback_model = "";
    next.fallback_base_url = "";
    next.fallback_api_key = "";
    next.fallback_credential_mode = "none";
  } else {
    let fallbackMode = current.fallback_credential_mode;
    if (
      fallbackProviderChanged
      && current.fallback_provider === "none"
      && requestedFallbackMode === undefined
      && !explicitFallbackKey
      && !patch.clear_fallback_api_key
      && !fallbackBaseUrlProvided
    ) {
      fallbackMode = "inherit";
    }
    if (explicitFallbackKey) {
      next.fallback_api_key = explicitFallbackKey;
      fallbackMode = "own";
    } else if (patch.clear_fallback_api_key) {
      next.fallback_api_key = "";
      fallbackMode = "none";
    } else if (requestedFallbackMode !== undefined) {
      fallbackMode = requestedFallbackMode;
    }
    if (fallbackMode === "inherit" && !explicitFallbackKey) next.fallback_api_key = "";
    if (fallbackMode === "none" && !explicitFallbackKey) next.fallback_api_key = "";
    if (fallbackProviderChanged && !explicitFallbackKey) next.fallback_api_key = "";
    // Switching provider without an explicit endpoint drops the previous
    // provider's endpoint so the vault/default of the NEW provider wins.
    if (fallbackProviderChanged && !(fallbackBaseUrlProvided && patch.fallback_base_url.trim())) {
      next.fallback_base_url = "";
    }
    const previousFallbackBaseUrl = slotBaseUrl(current.fallback_provider, current.fallback_base_url);
    const fallbackVaultBaseAllowed = fallbackProviderChanged && patch.fallback_base_url === undefined;
    next.fallback_base_url = slotBaseUrl(next.fallback_provider, next.fallback_base_url, fallbackVaultBaseAllowed);
    const fallbackEndpointChanged = comparableHubBotBaseUrl(next.fallback_base_url)
      !== comparableHubBotBaseUrl(previousFallbackBaseUrl);
    if (!explicitFallbackKey && fallbackEndpointChanged) {
      next.fallback_api_key = "";
    }
    if (fallbackMode === "inherit" && !fallbackBaseUrlProvided) {
      const changedToInherit = requestedFallbackMode === "inherit"
        || fallbackProviderChanged
        || !current.fallback_base_url;
      if (changedToInherit) {
        const vaultBase = inheritVaultBaseFor(next.fallback_provider);
        if (vaultBase) next.fallback_base_url = vaultBase;
      }
    }
    next.fallback_credential_mode = fallbackMode;
  }
  // Frontier key scoping: a key is bound to the provider AND the endpoint it
  // was saved for, so switching either drops the in-flight key unless a new key
  // is supplied (the vault entry keeps the old key bound to the old endpoint).
  const newFrontierKey = typeof patch.frontier_api_key === "string" ? patch.frontier_api_key.trim() : "";
  const frontierBaseUrlProvided = typeof patch.frontier_base_url === "string";
  if (next.frontier_provider === "none") {
    // A disabled Frontier slot keeps no stale model/base/key/effort material.
    next.frontier_provider = "none";
    next.frontier_model = "";
    next.frontier_base_url = "";
    next.frontier_api_key = "";
    next.frontier_credential_mode = "none";
    next.frontier_reasoning_effort = "";
  } else {
    const frontierProviderChanged = next.frontier_provider !== current.frontier_provider;
    let frontierMode = current.frontier_credential_mode;
    if (
      frontierProviderChanged
      && current.frontier_provider === "none"
      && requestedFrontierMode === undefined
      && !newFrontierKey
      && !patch.clear_frontier_api_key
      && !frontierBaseUrlProvided
    ) {
      frontierMode = "inherit";
    }
    if (newFrontierKey) {
      next.frontier_api_key = newFrontierKey;
      frontierMode = "own";
    } else if (patch.clear_frontier_api_key) {
      next.frontier_api_key = "";
      frontierMode = "none";
    } else if (requestedFrontierMode !== undefined) {
      frontierMode = requestedFrontierMode;
    }
    if (frontierMode === "inherit" && !newFrontierKey) next.frontier_api_key = "";
    if (frontierMode === "none" && !newFrontierKey) next.frontier_api_key = "";
    if (frontierProviderChanged) {
      // Previous provider's key/endpoint never follow the new provider, even
      // when the caller passes the same base_url for the new provider.
      if (!newFrontierKey) next.frontier_api_key = "";
      if (!(frontierBaseUrlProvided && patch.frontier_base_url.trim())) {
        next.frontier_base_url = "";
      }
    }
    const previousFrontierBaseUrl = slotBaseUrl(current.frontier_provider, current.frontier_base_url);
    const frontierVaultBaseAllowed = frontierProviderChanged && patch.frontier_base_url === undefined;
    next.frontier_base_url = slotBaseUrl(next.frontier_provider, next.frontier_base_url, frontierVaultBaseAllowed);
    const frontierEndpointChanged = comparableHubBotBaseUrl(next.frontier_base_url)
      !== comparableHubBotBaseUrl(previousFrontierBaseUrl);
    if (!newFrontierKey && frontierEndpointChanged) {
      next.frontier_api_key = "";
    }
    if (frontierMode === "inherit" && !frontierBaseUrlProvided) {
      const changedToInherit = requestedFrontierMode === "inherit"
        || frontierProviderChanged
        || !current.frontier_base_url;
      if (changedToInherit) {
        const vaultBase = inheritVaultBaseFor(next.frontier_provider);
        if (vaultBase) next.frontier_base_url = vaultBase;
      }
    }
    next.frontier_credential_mode = frontierMode;
  }
  if (Array.isArray(patch.fallback_models)) {
    // The chain is authoritative: flat fields become a mirror of entry [0].
    next.fallback_models = applyHubBotFallbackModelsPatch(
      current.fallback_models,
      patch.fallback_models,
      (provider) => inheritVaultBaseFor(provider),
      (provider, baseUrl, model, apiKey) => persistHubBotVaultCredential(vault, provider, baseUrl, model, apiKey),
    );
    const head = next.fallback_models[0];
    next.fallback_provider = head?.provider ?? "none";
    next.fallback_model = head?.model ?? "";
    next.fallback_base_url = head?.base_url ?? "";
    next.fallback_api_key = head?.api_key ?? "";
    next.fallback_credential_mode = head
      ? legacyHubBotCredentialMode(head.credential_mode, head.api_key)
      : "none";
  } else if (next.fallback_provider === "none") {
    next.fallback_models = [];
  } else {
    // Legacy single-tier save: the (already key-scoped) flat tier replaces
    // entry [0] and the rest of the chain is kept in order. Blank stored tail
    // endpoints resolve to the catalog default (never a vault custom URL).
    const head = normalizeHubBotFallbackModel({
      provider: next.fallback_provider,
      model: next.fallback_model,
      base_url: next.fallback_base_url,
      api_key: next.fallback_api_key,
      credential_mode: next.fallback_credential_mode,
    });
    const tail = current.fallback_models.slice(1).map((entry) => ({
      ...entry,
      base_url: slotBaseUrl(entry.provider, entry.base_url),
    }));
    next.fallback_models = [...(head ? [head] : []), ...tail]
      .slice(0, HUBBOT_FALLBACK_MODELS_MAX);
  }
  const spec = getHubBotProvider(next.provider);
  // Feeds the vault write below: an endpoint change without a new key must leave
  // the stored vault row alone instead of rebinding the old key to the new URL.
  let primaryEndpointChanged = false;
  let explicitPrimaryKey = "";
  if (!spec || next.provider === "none") {
    const primaryProviderChanged = current.provider !== "none";
    next.provider = "none";
    next.auth_type = "none";
    next.model = "";
    next.base_url = "";
    next.api_key = "";
    if (primaryProviderChanged && patch.reasoning_effort === undefined && next.reasoning_effort !== "auto") {
      next.reasoning_effort = "auto";
      persistReasoningEffort = true;
    }
  } else {
    explicitPrimaryKey = typeof patch.api_key === "string" ? patch.api_key.trim() : "";
    const explicitPrimaryBaseUrl = typeof patch.base_url === "string" ? normalizeHubBotBaseUrl(patch.base_url) : "";
    const primaryProviderChanged = next.provider !== current.provider;
    // Provider switch: previous provider's credentials/base_url must never
    // follow the new provider unless the caller explicitly supplied new ones.
    if (primaryProviderChanged) {
      next.api_key = "";
      if (!explicitPrimaryBaseUrl) next.base_url = "";
      // Switching to any different provider accepts only an explicit non-empty
      // patch.model; the previous provider's model must never be inherited.
      next.model = typeof patch.model === "string" ? patch.model.trim() : "";
    }
    next.auth_type = spec.auth_type;
    if (next.auth_type !== "api_key") next.api_key = "";
    if (!next.model) next.model = spec.default_model;
    // Issue #459: never leave a stale reasoning_effort persisted across a
    // primary provider switch when the new provider+model does not support it
    // (for example zai `high` -> chatgpt-sub `cli_native` which only allows `auto`).
    if (primaryProviderChanged && patch.reasoning_effort === undefined) {
      const nextPreset = resolveHubBotModelReasoningPreset(next.provider, next.model);
      if (!nextPreset.levels.includes(next.reasoning_effort)) {
        next.reasoning_effort = "auto";
        persistReasoningEffort = true;
      }
    }
    // Endpoint resolution on BOTH sides with one precedence
    // (explicit -> catalog default). The vault endpoint is applied only when a
    // `모델 설정` provider switch omits `base_url`, restoring the custom
    // endpoint its key was saved for without leaking it into legacy slots.
    const previousBaseUrl = slotBaseUrl(current.provider, current.base_url);
    const primaryVaultBaseAllowed = primaryProviderChanged && patch.base_url === undefined;
    if (spec.api_style === "cli") {
      // CLI subscription providers never use base_url; always clear even if a
      // stale value was sent by an older client or stored previously.
      next.base_url = "";
    } else {
      next.base_url = slotBaseUrl(next.provider, next.base_url, primaryVaultBaseAllowed);
    }
    primaryEndpointChanged = comparableHubBotBaseUrl(next.base_url) !== comparableHubBotBaseUrl(previousBaseUrl);
    if (explicitPrimaryKey) next.api_key = explicitPrimaryKey;
    if (patch.clear_api_key) next.api_key = "";
    // A key is bound to the endpoint it was saved for: changing base_url
    // (even within the same provider) drops the in-flight key unless supplied
    // again. The vault entry is never rebound or deleted by this boundary.
    if (!explicitPrimaryKey && primaryEndpointChanged) next.api_key = "";
    // Vault resolution runs after the boundary drop-check. An env-inherited
    // primary never pulls env secrets through this path; only explicit stored
    // vault rows can be matched below.
    if (!next.api_key && !patch.clear_api_key) {
      next.api_key = hubBotVaultApiKeyFor(vault, next.provider, next.base_url);
    }
  }
  // `openai-compat` has no default endpoint/model: an unusable primary config
  // must be rejected with HTTP 400 BEFORE any auth store or settings mutation.
  if (next.provider === "openai-compat") {
    if (!next.base_url.trim()) {
      throw new RequestValidationError("openai-compat requires a non-empty base_url");
    }
    if (!next.model.trim()) {
      throw new RequestValidationError("openai-compat requires a non-empty model");
    }
  }
  // Frontier/fallback `openai-compat` slots are validated only when the incoming
  // patch touches those slots, so legacy/partial records never block config
  // loads or unrelated saves.
  if (touchesFrontierSlot && next.frontier_provider === "openai-compat" && !next.frontier_base_url.trim()) {
    throw new RequestValidationError("frontier_base_url is required for openai-compat");
  }
  if (touchesFallbackSlot) {
    if (next.fallback_provider === "openai-compat" && !next.fallback_base_url.trim()) {
      throw new RequestValidationError("fallback_base_url is required for openai-compat");
    }
    if (patch.fallback_models !== undefined) {
      for (const entry of next.fallback_models) {
        if (entry.provider === "openai-compat" && !entry.base_url.trim()) {
          throw new RequestValidationError("fallback_models entry base_url is required for openai-compat");
        }
      }
    }
  }
  if (next.auth_type !== "subscription") {
    // API-key providers still keep their key in hub_settings, but never stale OAuth material.
    if (patch.clear_oauth_token) next.oauth_token = "";
  }
  // Persist the saved credential rows into the per-provider vault.
  //
  // The vault is a per-provider, per-endpoint store, so:
  // - a row is ONLY removed by an explicit `clear_api_key` (or
  //   `deleteHubBotConfig`) — an unrelated save never drops a provider key;
  // - an endpoint change WITHOUT a new key leaves the row untouched (writing
  //   the new endpoint while keeping the old key would mis-bind that key);
  // - a frontier/fallback key typed in THIS save is recorded for its provider
  //   so switching tiers back never loses it. Those run first so the active
  //   primary row always wins when one provider fills several slots.
  if (newFrontierKey && next.frontier_provider !== "none") {
    persistHubBotVaultCredential(
      vault,
      next.frontier_provider,
      next.frontier_base_url,
      next.frontier_model,
      newFrontierKey,
    );
  }
  if (explicitFallbackKey && next.fallback_provider !== "none") {
    persistHubBotVaultCredential(
      vault,
      next.fallback_provider,
      next.fallback_base_url,
      next.fallback_model,
      explicitFallbackKey,
    );
  }
  const skipEnvPrimaryVaultWrite = envInheritedFromEnv && !explicitPrimaryKey && !patch.clear_api_key;
  if (next.provider !== "none" && !skipEnvPrimaryVaultWrite) {
    if (patch.clear_api_key) {
      persistHubBotVaultCredential(vault, next.provider, next.base_url, next.model, "", true);
    } else if (explicitPrimaryKey || !primaryEndpointChanged) {
      persistHubBotVaultCredential(
        vault,
        next.provider,
        next.base_url,
        next.model,
        next.auth_type === "api_key" ? next.api_key : "",
      );
    }
  }
  const store = hubBotCredentialStoreFor(host);
  const skipEnvPrimaryAuthMutation = envInheritedFromEnv
    && !patchedPrimaryProvider
    && !patch.clear_oauth_token
    && !(typeof patch.oauth_token === "string" && patch.oauth_token.trim())
    && !(typeof patch.oauth_refresh_token === "string" && patch.oauth_refresh_token.trim());
  if (skipEnvPrimaryAuthMutation) {
    // Leave env-inherited primary OAuth storage untouched on unrelated saves.
    next.oauth_token = current.oauth_token;
    next.oauth_refresh_token = current.oauth_refresh_token;
    next.oauth_refresh_url = current.oauth_refresh_url;
  } else if (next.auth_type === "subscription") {
    const existing = store.getProvider(next.provider);
    const oauthToken = patch.clear_oauth_token
      ? ""
      : (typeof patch.oauth_token === "string" && patch.oauth_token.trim()
        ? patch.oauth_token.trim()
        : (patch.provider && patch.provider !== current.provider ? "" : existing.oauth_token ?? current.oauth_token));
    const refreshToken = patch.clear_oauth_token
      ? ""
      : (typeof patch.oauth_refresh_token === "string" && patch.oauth_refresh_token.trim()
        ? patch.oauth_refresh_token.trim()
        : existing.oauth_refresh_token ?? (next.provider !== current.provider ? "" : current.oauth_refresh_token));
    if (oauthToken || refreshToken) {
      store.setProvider(next.provider, {
        oauth_token: oauthToken,
        oauth_refresh_token: refreshToken,
        oauth_refresh_url: next.oauth_refresh_url,
      });
    }
    next.oauth_token = oauthToken;
    next.oauth_refresh_token = refreshToken;
  } else {
    store.deleteProvider(next.provider);
    next.oauth_token = "";
    next.oauth_refresh_token = "";
    next.oauth_refresh_url = "";
  }
  const stored: StoredHubBotConfig = {
    ...(persistPrimaryProvider ? { provider: next.provider } : {}),
    ...(persistPrimaryAuthType ? { auth_type: next.auth_type } : {}),
    ...(persistPrimaryModel ? { model: next.model } : {}),
    ...(persistPrimaryBaseUrl ? { base_url: next.base_url } : {}),
    ...(next.auth_type === "api_key" && next.api_key && (persistPrimaryProvider || explicitPrimaryKey)
      ? { api_key: next.api_key }
      : {}),
    oauth_refresh_url: next.oauth_refresh_url,
    confirm_before_action: next.confirm_before_action,
    action_autonomy: next.action_autonomy,
    deploy_autonomy: next.deploy_autonomy,
    auto_welcome: next.auto_welcome,
    proactive_watchdog: next.proactive_watchdog,
    ...(persistStallThreshold ? { stall_threshold_minutes: clampStallThresholdMinutes(next.stall_threshold_minutes) } : {}),
    system_prompt_extra: next.system_prompt_extra,
    ...(persistUserTimezone ? { user_timezone: next.user_timezone } : {}),
    ...(persistReasoningEffort
      ? { reasoning_effort: normalizeHubBotReasoningEffort(next.reasoning_effort) ?? "auto" }
      : {}),
    decision_mode: normalizeDecisionMode(next.decision_mode),
    decision_provider: normalizeDecisionProviderSlug(next.decision_provider),
    decision_model: next.decision_model,
    decision_base_url: normalizeHubBotBaseUrl(next.decision_base_url),
    ...(next.decision_api_key ? { decision_api_key: next.decision_api_key } : {}),
    decision_credential_mode: next.decision_credential_mode,
    decision_confidence_threshold: clampDecisionConfidenceThreshold(next.decision_confidence_threshold),
    fallback_provider: normalizeHubBotFallbackProvider(next.fallback_provider),
    fallback_model: next.fallback_model,
    fallback_base_url: normalizeHubBotBaseUrl(next.fallback_base_url),
    ...(next.fallback_api_key ? { fallback_api_key: next.fallback_api_key } : {}),
    fallback_credential_mode: next.fallback_credential_mode,
    ...(next.fallback_models.length
      ? {
        fallback_models: next.fallback_models.map((entry) => ({
          provider: entry.provider,
          model: entry.model,
          base_url: entry.base_url,
          credential_mode: legacyHubBotCredentialMode(entry.credential_mode, entry.api_key),
          ...(entry.api_key ? { api_key: entry.api_key } : {}),
        })),
      }
      : {}),
    frontier_provider: normalizeHubBotFallbackProvider(next.frontier_provider),
    frontier_model: next.frontier_model,
    frontier_base_url: normalizeHubBotBaseUrl(next.frontier_base_url),
    frontier_credential_mode: next.frontier_credential_mode,
    frontier_reasoning_effort: next.frontier_reasoning_effort,
    ...(next.frontier_api_key ? { frontier_api_key: next.frontier_api_key } : {}),
    web_search_provider: normalizeHubBotWebSearchProvider(next.web_search_provider),
    ...(next.firecrawl_api_key ? { firecrawl_api_key: next.firecrawl_api_key } : {}),
    ...(next.tavily_api_key ? { tavily_api_key: next.tavily_api_key } : {}),
    ...(Object.keys(vault).length ? { provider_credentials: vault } : {}),
  };
  host.setSetting(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify(stored));
  clearHubBotProviderModelsCache();
  return next;
}

export function deleteHubBotConfig(host: HubBotSettingStore): void {
  const current = loadHubBotConfig(host);
  // Removing the config blob also clears the additive decision-model fields
  // (mode/provider/model/base/key), so `DELETE` is a clean, fully reversible reset.
  host.deleteSetting(HUBBOT_CONFIG_SETTING_KEY);
  const store = hubBotCredentialStoreFor(host);
  if (current.provider && current.provider !== "none") store.deleteProvider(current.provider);
  store.deleteProvider("oauth-bearer");
  clearHubBotProviderModelsCache();
}

export function deriveHubBotMode(config: HubBotConfig): HubBotMode {
  if (!config.provider || config.provider === "none") return "builtin_stage1";
  const spec = getHubBotProvider(config.provider);
  if (!spec) return "builtin_stage1";
  if (spec.auth_type === "subscription") {
    // Keyless local gateways (ocx-proxy) and OAuth-bearer endpoints authenticate
    // through their base_url/token, so a pasted base_url alone is autonomous.
    if (spec.api_style === "cli") return "autonomous";
    if (!spec.requires_api_key) return (config.oauth_token || config.base_url) ? "autonomous" : "builtin_stage1";
    return config.oauth_token ? "autonomous" : "builtin_stage1";
  }
  if (spec.auth_type === "api_key") {
    if (spec.requires_api_key) return config.api_key ? "autonomous" : "builtin_stage1";
    // Custom OpenAI-compatible endpoints have no default endpoint/model: both
    // an explicit base_url AND model are required before autonomous mode.
    if (spec.id === "openai-compat") {
      return config.base_url.trim() && config.model.trim() ? "autonomous" : "builtin_stage1";
    }
    return config.api_key || config.base_url ? "autonomous" : "builtin_stage1";
  }
  return "builtin_stage1";
}

export function toPublicHubBotConfig(config: HubBotConfig): HubBotPublicConfig {
  const mode = deriveHubBotMode(config);
  // `configured` must mean "actually usable right now". An auto-populated
  // default base_url is NOT a credential (e.g. zai without an api_key).
  const configured = mode === "autonomous";
  return {
    mode,
    provider: config.provider,
    auth_type: config.auth_type,
    model: config.model,
    base_url: config.base_url,
    has_api_key: Boolean(config.api_key),
    api_key_hint: maskSecret(config.api_key),
    has_oauth_token: Boolean(config.oauth_token),
    oauth_token_hint: maskSecret(config.oauth_token),
    oauth_refresh_url: config.oauth_refresh_url,
    confirm_before_action: config.confirm_before_action,
    action_autonomy: config.action_autonomy,
    deploy_autonomy: config.deploy_autonomy,
    auto_welcome: config.auto_welcome,
    proactive_watchdog: config.proactive_watchdog,
    stall_threshold_minutes: config.stall_threshold_minutes,
    system_prompt_extra: config.system_prompt_extra,
    user_timezone: config.user_timezone,
    resolved_timezone: resolveHubBotUserTimeZone(config.user_timezone),
    reasoning_effort: config.reasoning_effort,
    reasoning_capabilities: hubBotReasoningCapabilitiesFor(config.provider, config.model, [
      config.model,
      config.frontier_model,
      config.fallback_model,
      ...config.fallback_models.map((entry) => entry.model),
      config.decision_model,
    ]),
    configured,
    decision_mode: config.decision_mode,
    decision_enabled: config.decision_mode !== "off",
    decision_provider: config.decision_provider,
    decision_model: config.decision_model,
    decision_base_url: config.decision_base_url,
    decision_credential_mode: legacyHubBotCredentialMode(config.decision_credential_mode, config.decision_api_key),
    has_decision_api_key: Boolean(config.decision_api_key),
    decision_api_key_configured: Boolean(config.decision_api_key),
    decision_api_key_hint: maskSecret(config.decision_api_key),
    decision_confidence_threshold: config.decision_confidence_threshold,
    fallback_provider: config.fallback_provider,
    fallback_model: config.fallback_model,
    fallback_base_url: config.fallback_base_url,
    fallback_credential_mode: legacyHubBotCredentialMode(config.fallback_credential_mode, config.fallback_api_key),
    has_fallback_api_key: Boolean(config.fallback_api_key),
    fallback_api_key_hint: maskSecret(config.fallback_api_key),
    fallback_models: publicHubBotFallbackModels(config.fallback_models),
    frontier_provider: config.frontier_provider,
    frontier_model: config.frontier_model,
    frontier_base_url: config.frontier_base_url,
    frontier_credential_mode: legacyHubBotCredentialMode(config.frontier_credential_mode, config.frontier_api_key),
    has_frontier_api_key: Boolean(config.frontier_api_key),
    frontier_api_key_hint: maskSecret(config.frontier_api_key),
    frontier_reasoning_effort: config.frontier_reasoning_effort,
    web_search_provider: config.web_search_provider,
    has_firecrawl_api_key: Boolean(config.firecrawl_api_key),
    firecrawl_api_key_hint: maskSecret(config.firecrawl_api_key),
    has_tavily_api_key: Boolean(config.tavily_api_key),
    tavily_api_key_hint: maskSecret(config.tavily_api_key),
  };
}

export function publicHubBotConfig(host: HubBotSettingStore): HubBotPublicConfig {
  return toPublicHubBotConfig(loadHubBotConfig(host));
}

export type HubBotProviderConnectionStatus = "connected" | "installed" | "disconnected";

export interface HubBotProviderConnection {
  connected: boolean;
  connection_status: HubBotProviderConnectionStatus;
  /** Masked, display-only hint (never a raw secret). */
  connection_hint: string;
}

/**
 * Derives the "Connected vs Not Connected" state of one catalog provider from
 * the active config (primary + fallback chain keys, keyless endpoints) and the
 * subscription CLI probe. Only masked hints ever leave this function.
 */
export function hubBotProviderConnection(
  spec: HubBotProviderSpec,
  config?: HubBotConfig | null,
  clis?: HubBotSubscriptionClis | null,
  savedCredential?: StoredHubBotProviderCredential | null,
): HubBotProviderConnection {
  const state = (connection_status: HubBotProviderConnectionStatus, connection_hint = ""): HubBotProviderConnection => ({
    connected: connection_status === "connected",
    connection_status,
    connection_hint,
  });
  const vault = config && typeof config === "object" ? HUBBOT_CONFIG_VAULT.get(config) : undefined;
  const saved = savedCredential ?? vault?.[spec.id] ?? vault?.[normalizeHubBotProviderId(spec.id)];
  const isPrimary = config?.provider === spec.id;
  const chain = (config?.fallback_models ?? []).filter((entry) => entry.provider === spec.id);
  const isFrontier = Boolean(config && config.frontier_provider !== "none" && config.frontier_provider === spec.id);
  const apiKey = (isPrimary && spec.auth_type === "api_key" ? config?.api_key : "")
    || chain.find((entry) => entry.api_key)?.api_key
    || (isFrontier ? config?.frontier_api_key : "")
    || asTrimmedString(saved?.api_key)
    || "";
  if (apiKey) return state("connected", maskSecret(apiKey));
  const cli = spec.cli ? clis?.[spec.cli as keyof HubBotSubscriptionClis] : undefined;
  if (cli?.logged_in) return state("connected", "CLI 로그인됨");
  if (cli?.installed) return state("installed", "CLI 설치됨 · 로그인 필요");
  if (spec.api_style === "cli") return state("disconnected");
  if (isPrimary && config?.oauth_token) return state("connected", maskSecret(config.oauth_token));
  if (spec.free_tier && !spec.requires_api_key) return state("connected", "무료 · 키 불필요");
  if (!spec.requires_api_key && config && ((isPrimary && deriveHubBotMode(config) === "autonomous") || chain.length || isFrontier)) {
    return state("connected", "키 불필요");
  }
  return state("disconnected");
}

export function publicHubBotProviders(context: {
  config?: HubBotConfig | null;
  subscription_clis?: HubBotSubscriptionClis | null;
  provider_credentials?: Record<string, StoredHubBotProviderCredential>;
} = {}): Array<Record<string, unknown>> {
  const vault = context.provider_credentials
    ?? (context.config && typeof context.config === "object" ? HUBBOT_CONFIG_VAULT.get(context.config) : undefined)
    ?? {};
  return HUBBOT_PROVIDERS.map((p) => {
    const saved = vault[p.id] ?? vault[normalizeHubBotProviderId(p.id)];
    const savedModel = asTrimmedString(saved?.model);
    const savedBaseUrl = normalizeHubBotBaseUrl(asTrimmedString(saved?.base_url));
    return {
      id: p.id,
      label: p.label,
      auth_type: p.auth_type,
      api_style: p.api_style,
      default_base_url: p.default_base_url,
      default_model: p.default_model,
      requires_api_key: p.requires_api_key,
      cli: p.cli ?? null,
      supports_paste_code: Boolean(p.supports_paste_code),
      allow_hosts: p.allow_hosts ?? [],
      allow_private_http: Boolean(p.allow_private_http),
      // Free-tier metadata (OpenCode Zen): emitted only when the catalog entry
      // defines it, so every pre-existing provider serializes byte-identically.
      ...(p.models ? { models: [...p.models] } : {}),
      ...(p.signup_url ? { signup_url: p.signup_url } : {}),
      ...(p.auth_url ? { auth_url: p.auth_url } : {}),
      ...(p.free_tier ? { free_tier: true } : {}),
      ...(p.api_key_optional_for_free ? { api_key_optional_for_free: true } : {}),
      ...(p.api_style === "cli" ? { reasoning_note: HUBBOT_REASONING_CLI_NATIVE_NOTE } : {}),
      ...(savedModel ? { saved_model: savedModel } : {}),
      ...(savedBaseUrl ? { saved_base_url: savedBaseUrl } : {}),
      ...hubBotProviderConnection(p, context.config, context.subscription_clis, saved),
    };
  });
}

/**
 * Hub-serialized decision provider catalog (`decision_providers` in the
 * `GET /api/hubbot/config` envelope). Field names match what the Web drawer
 * and the mobile model parsers already read; `requires_api_key` mirrors
 * `needs_key` for clients that spell it that way.
 */
export function publicHubBotDecisionProviders(): Array<Record<string, unknown>> {
  return HUBBOT_DECISION_PROVIDERS.map((p) => ({
    id: p.id,
    label: p.label,
    api_style: p.api_style,
    default_base_url: p.default_base_url,
    default_model: p.default_model,
    needs_key: p.needs_key,
    requires_api_key: p.needs_key,
    allow_private_http: p.allow_private_http,
    // Display-only capability flag derived from the catalog description
    // convention ("출력 토큰 0" = native zero-output-token decision).
    zero_output_tokens: p.description.startsWith("출력 토큰 0"),
    description: p.description,
    description_en: p.description_en,
    ...(p.models ? { models: [...p.models] } : {}),
    ...(p.signup_url ? { signup_url: p.signup_url } : {}),
    ...(p.free_tier ? { free_tier: true } : {}),
  }));
}

/**
 * OpenCode Zen free-fallback defaults advertised by `GET /api/hubbot/config`
 * (`opencode_defaults`). Web & Mobile use this as the one-click free-tier
 * preset for both the LLM brain and the 2-tier decision router; the hub stays
 * the SSOT so clients never hardcode model ids.
 */
export const HUBBOT_OPENCODE_DEFAULTS: Readonly<{
  llm_provider: string;
  llm_model: string;
  decision_provider: string;
  decision_model: string;
  base_url: string;
  auth_url: string;
}> = Object.freeze({
  llm_provider: "opencode",
  llm_model: "deepseek-v4.1-flash-free",
  decision_provider: "opencode",
  decision_model: "jev-1.13-free",
  base_url: "https://opencode.ai/zen/v1",
  auth_url: "https://opencode.ai/auth",
});

// ---------------------------------------------------------------------------
// SSRF-safe URL validation
// ---------------------------------------------------------------------------

/**
 * Normalizes a HubBot base URL without ever touching the hostname:
 * - trims whitespace and trailing slashes
 * - strips an exact trailing `/chat/completions` or `/messages` path suffix
 *   (users routinely paste the full endpoint instead of the API base)
 * - preserves `/v1`, `/v4`, `/v3`, `/coding/v1`, ... exactly as entered.
 */
export function normalizeHubBotBaseUrl(raw: string): string {
  let value = (raw ?? "").trim();
  if (!value) return "";
  value = value.replace(/\/+$/, "");
  value = value.replace(/\/(chat\/completions|messages)$/i, "");
  value = value.replace(/\/+$/, "");
  return value;
}

/**
 * Comparable endpoint key for credential scoping: case-insensitive scheme+host
 * (WHATWG URL lowercases both), trailing-slash-free path, and query/hash kept
 * verbatim. Two base URLs that normalize to the same key are the same endpoint.
 */
export function comparableHubBotBaseUrl(raw: string): string {
  const normalized = normalizeHubBotBaseUrl(raw);
  if (!normalized) return "";
  try {
    const parsed = new URL(normalized);
    const path = parsed.pathname.replace(/\/+$/, "");
    return `${parsed.protocol}//${parsed.host}${path}${parsed.search}${parsed.hash}`;
  } catch {
    return normalized;
  }
}

/**
 * Whether `env.HUBBOT_API_KEY` belongs to `(provider, baseUrl)` during a
 * connectivity probe. For a custom `openai-compat` endpoint the env key is
 * forwarded ONLY when `env.HUBBOT_PROVIDER` normalizes to `openai-compat` and
 * the normalized base URLs match; otherwise no key crosses endpoints.
 */
function hubBotEnvApiKeyForEndpoint(provider: string, baseUrl: string): string {
  const raw = asTrimmedString(process.env.HUBBOT_API_KEY);
  if (!raw) return "";
  if (provider !== "openai-compat") return raw;
  const envProvider = normalizeHubBotProviderId(asTrimmedString(process.env.HUBBOT_PROVIDER));
  const envUrl = comparableHubBotBaseUrl(asTrimmedString(process.env.HUBBOT_BASE_URL));
  const target = comparableHubBotBaseUrl(baseUrl);
  return envProvider === "openai-compat" && envUrl !== "" && envUrl === target ? raw : "";
}

function isLoopbackHostname(hostname: string): boolean {
  const h = hostname.trim().toLowerCase().replace(/^\[|\]$/g, "");
  return h === "127.0.0.1" || h === "localhost" || h === "::1" || /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h);
}

function isCloudMetadataOrLinkLocalHost(hostname: string): boolean {
  const h = hostname.trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!h) return false;
  if (h === "metadata" || h === "metadata.google.internal") return true;
  if (h === "0.0.0.0" || h === "::") return true;
  if (h === "fd00:ec2::254") return true;
  if (/^fe80:/.test(h)) return true;
  if (/^169\.254\./.test(h)) return true;
  return false;
}

function isPrivateIPv4(host: string): boolean {
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
  if (!m) return false;
  const octets = m.slice(1).map(Number);
  if (octets.some((n) => n < 0 || n > 255)) return true;
  const [a, b] = octets;
  if (a === 10 || a === 0) return true;
  if (a === 127) return false; // explicit loopback is handled separately
  if (a === 169 && b === 254) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  if (a === 100 && b >= 64 && b <= 127) return true;
  return false;
}

function isPrivateLanHost(host: string): boolean {
  if (isPrivateIPv4(host)) return true;
  return host === "host.docker.internal" || host.endsWith(".local");
}

export interface HubBotUrlValidation {
  ok: boolean;
  url?: string;
  error?: string;
}

export function validateHubBotUrl(
  raw: string,
  opts: { optional?: boolean; provider?: string; allow_private_http?: boolean } = {},
): HubBotUrlValidation {
  const value = normalizeHubBotBaseUrl(raw);
  if (!value) return opts.optional ? { ok: true, url: "" } : { ok: false, error: "base_url is required" };
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return { ok: false, error: "base_url must be a valid URL" };
  }
  if (parsed.username || parsed.password) return { ok: false, error: "base_url must not contain credentials" };
  // SECURITY (ordering matters): scheme + cloud metadata / link-local / unspecified
  // hosts are rejected FIRST and unconditionally, BEFORE any allow_private_http
  // evaluation, so no provider flag can ever whitelist a metadata endpoint.
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return { ok: false, error: "base_url scheme is not allowed" };
  }
  const host = parsed.hostname.trim().toLowerCase();
  if (!host) return { ok: false, error: "base_url must include a host" };
  if (isCloudMetadataOrLinkLocalHost(host)) {
    return { ok: false, error: "base_url must not target a cloud metadata or link-local endpoint" };
  }
  if (parsed.protocol === "https:") {
    if (isPrivateIPv4(host) || host === "0.0.0.0") {
      return { ok: false, error: "base_url must not target a private network address" };
    }
    return { ok: true, url: value };
  }
  // http:// — loopback is always fine for local development, everything else
  // requires an explicit provider opt-in (`allow_private_http: true`).
  if (isLoopbackHostname(host)) return { ok: true, url: value };
  const spec = getHubBotProvider(opts.provider ?? "");
  const allowPrivate = opts.allow_private_http ?? Boolean(spec?.allow_private_http);
  if (!allowPrivate) {
    return { ok: false, error: "http:// base_url is only allowed for loopback (127.0.0.1 / localhost / [::1]) or local/compatible providers" };
  }
  if (isPrivateLanHost(host)) return { ok: true, url: value };
  return { ok: false, error: "http:// base_url must target a loopback, private LAN or Docker host" };
}

// ---------------------------------------------------------------------------
// CLI probing and subscription auth flows
// ---------------------------------------------------------------------------

export interface HubBotCliStatus {
  installed: boolean;
  logged_in: boolean;
  detail: string;
}

export interface HubBotSubscriptionClis {
  codex: HubBotCliStatus;
  claude: HubBotCliStatus;
  grok: HubBotCliStatus;
}

export type HubBotFlowPhase = "waiting" | "succeeded" | "failed" | "cancelled" | "expired";

export interface HubBotAuthFlow {
  flow_id: string;
  provider: string;
  phase: HubBotFlowPhase;
  authorization_url: string | null;
  user_code: string | null;
  accepts_code_paste: boolean;
  cli_installed: boolean;
  message: string;
  started_at: string;
  expires_at: string;
}

interface ActiveFlow extends HubBotAuthFlow {
  process?: ReturnType<typeof Bun.spawn>;
  stdin?: { write(data: string): void; flush?: () => void; end?: () => void };
  timer?: ReturnType<typeof setTimeout>;
  done: boolean;
}

function stripAnsi(line: string): string {
  return line
    .replace(/\x1B\[[0-?]*[ -/]*[@-~]/g, "")
    .replace(/\x1B\][^\x07]*(?:\x07|\x1B\\)/g, "")
    .replace(/\r/g, "");
}

function extractAllowListedUrl(text: string, allowHosts: string[]): string | null {
  const matches = text.match(/https?:\/\/[^\s<>"'`]+/g) ?? [];
  for (const raw of matches) {
    const cleaned = raw.replace(/[),.;\]]+$/g, "");
    try {
      const parsed = new URL(cleaned);
      if (parsed.protocol !== "https:") continue;
      const host = parsed.hostname.toLowerCase();
      const allowed = allowHosts.some((entry) => {
        const h = entry.toLowerCase();
        return host === h || host.endsWith(`.${h}`);
      });
      if (allowed) return cleaned;
    } catch { /* ignore malformed URL */ }
  }
  return null;
}

const USER_CODE_REJECT = new Set([
  "true", "false", "null", "none", "undefined", "code", "paste", "login", "token",
  "challenge", "verifier", "state", "scope", "http", "https",
]);

function looksLikeUserCode(candidate: string): boolean {
  if (USER_CODE_REJECT.has(candidate.toLowerCase())) return false;
  return /\d/.test(candidate) || /^[A-Z]+(?:-[A-Z]+)+$/.test(candidate);
}

export function extractUserCode(text: string): string | null {
  // OAuth authorize URLs carry params like ?code=true; never read codes from URLs.
  const stripped = (text ?? "").replace(/https?:\/\/\S+/gi, " ");
  const patterns = [
    /(?:enter|use|submit)?\s*(?:the\s+)?(?:user\s*)?code[^A-Za-z0-9]{0,8}([A-Z0-9]{4,}(?:-[A-Z0-9]{4,})*)/gi,
    /\b([A-Z0-9]{4,8}-[A-Z0-9]{4,8})\b/g,
    /(?:코드)[^A-Za-z0-9]{0,8}([A-Za-z0-9-]{4,})/g,
  ];
  for (const re of patterns) {
    for (const m of stripped.matchAll(re)) {
      const candidate = (m[1] ?? "").trim();
      if (candidate && looksLikeUserCode(candidate)) return candidate;
    }
  }
  return null;
}

function sanitizePastedCode(code: string): string {
  return (code ?? "")
    .replace(/[\x00-\x1f\x7f]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 512);
}

async function collectProcess(proc: ReturnType<typeof Bun.spawn>, timeoutMs: number, signal?: AbortSignal): Promise<{
  code: number | null;
  stdout: string;
  stderr: string;
  timedOut: boolean;
}> {
  let timedOut = false;
  const stdoutPromise = (async () => {
    try { return await new Response(proc.stdout as ReadableStream<Uint8Array>).text(); } catch { return ""; }
  })();
  const stderrPromise = (async () => {
    try { return await new Response(proc.stderr as ReadableStream<Uint8Array>).text(); } catch { return ""; }
  })();
  const timer = setTimeout(() => {
    timedOut = true;
    try { proc.kill("SIGKILL"); } catch { /* ignore */ }
  }, timeoutMs);
  const onAbort = () => {
    try { proc.kill("SIGKILL"); } catch { /* ignore */ }
  };
  if (signal) {
    if (signal.aborted) onAbort();
    else signal.addEventListener("abort", onAbort, { once: true });
  }
  let code: number | null = null;
  try {
    code = await proc.exited;
  } catch {
    code = null;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
  const [stdout, stderr] = await Promise.all([stdoutPromise, stderrPromise]);
  return { code, stdout, stderr, timedOut };
}

function mockCliStatuses(): HubBotSubscriptionClis | null {
  const raw = (process.env.HUBBOT_CLI_PROBE_MOCK ?? "").trim();
  if (!raw) return null;
  if (raw === "1" || raw === "true") {
    const missing = { installed: false, logged_in: false, detail: "CLI 미설치" };
    return { codex: { ...missing }, claude: { ...missing }, grok: { ...missing } };
  }
  try {
    const parsed = JSON.parse(raw) as Partial<HubBotSubscriptionClis>;
    const fallback = { installed: false, logged_in: false, detail: "CLI 미설치" };
    return {
      codex: { ...fallback, ...(parsed.codex ?? {}) },
      claude: { ...fallback, ...(parsed.claude ?? {}) },
      grok: { ...fallback, ...(parsed.grok ?? {}) },
    };
  } catch {
    return null;
  }
}

function authFileExists(...candidates: string[]): boolean {
  const home = process.env.HOME ?? "";
  return candidates.some((name) => {
    try { return existsSync(join(home, name)); } catch { return false; }
  });
}

export class HubBotAuthController {
  readonly store: HubBotCredentialStore;
  private flows = new Map<string, ActiveFlow>();
  private probeCache: { at: number; value: HubBotSubscriptionClis } | null = null;

  constructor(private readonly host: HubBotSettingStore) {
    this.store = hubBotCredentialStoreFor(host);
  }

  private nowIso(): string {
    return new Date().toISOString();
  }

  private publicFlow(flow: ActiveFlow): HubBotAuthFlow {
    return {
      flow_id: flow.flow_id,
      provider: flow.provider,
      phase: flow.phase,
      authorization_url: flow.authorization_url,
      user_code: flow.user_code,
      accepts_code_paste: flow.accepts_code_paste,
      cli_installed: flow.cli_installed,
      message: flow.message,
      started_at: flow.started_at,
      expires_at: flow.expires_at,
    };
  }

  private expireStale(): void {
    const now = Date.now();
    for (const flow of this.flows.values()) {
      if (flow.done) continue;
      if (Date.parse(flow.expires_at) <= now) {
        this.finishFlow(flow, "expired", "인증 대기 시간(10분)이 만료되었습니다. 다시 시작해 주세요.");
      }
    }
  }

  private finishFlow(flow: ActiveFlow, phase: HubBotFlowPhase, message: string): void {
    if (flow.done) return;
    flow.done = true;
    flow.phase = phase;
    flow.message = message;
    if (flow.timer) {
      clearTimeout(flow.timer);
      flow.timer = undefined;
    }
    if (phase !== "waiting") {
      try { flow.process?.kill("SIGTERM"); } catch { /* ignore */ }
    }
  }

  async probeSubscriptionClis(force = false): Promise<HubBotSubscriptionClis> {
    const mocked = mockCliStatuses();
    if (mocked) return mocked;
    if (!force && this.probeCache && Date.now() - this.probeCache.at < HUBBOT_CLI_PROBE_CACHE_TTL_MS) return this.probeCache.value;
    const [codex, claude, grok] = await Promise.all([
      this.probeOne("codex", ["--version"], ["login", "status", "--json"], [".codex/auth.json"]),
      this.probeOne("claude", ["--version"], ["auth", "status", "--json"], [".claude/.credentials.json"]),
      this.probeOne("grok", ["--version"], ["auth", "status", "--json"], [".grok/auth.json", ".config/grok/auth.json"]),
    ]);
    const value: HubBotSubscriptionClis = { codex, claude, grok };
    this.probeCache = { at: Date.now(), value };
    return value;
  }

  private async probeOne(
    binary: string,
    versionArgs: string[],
    loginArgs: string[],
    authFiles: string[],
  ): Promise<HubBotCliStatus> {
    let installed = false;
    let detail = "CLI 미설치";
    try {
      const proc = Bun.spawn([binary, ...versionArgs], { stdout: "pipe", stderr: "pipe", env: scrubVaultEnv(process.env) });
      const result = await collectProcess(proc, 2500);
      installed = result.code === 0 && !result.timedOut;
      if (installed) detail = "CLI 설치됨 · 로그인 확인 필요";
    } catch {
      return { installed: false, logged_in: false, detail: "CLI 미설치" };
    }
    if (!installed) return { installed: false, logged_in: false, detail };
    if (authFileExists(...authFiles)) {
      return { installed: true, logged_in: true, detail: "설치됨 · 로그인됨" };
    }
    try {
      // Asking the CLI itself can take a few seconds on a cold start.
      const proc = Bun.spawn([binary, ...loginArgs], { stdout: "pipe", stderr: "pipe", env: scrubVaultEnv(process.env) });
      const result = await collectProcess(proc, 8000);
      const combined = stripAnsi(`${result.stdout}\n${result.stderr}`).trim();
      let loggedIn = result.code === 0 && !result.timedOut;
      try {
        const parsed = JSON.parse(result.stdout.trim()) as Record<string, unknown>;
        const flag = parsed.logged_in ?? parsed.loggedIn ?? parsed.authenticated;
        if (typeof flag === "boolean") loggedIn = flag;
        const status = String(parsed.status ?? "").toLowerCase();
        if (status) loggedIn = status === "logged_in" || status === "authenticated" || status === "ok";
      } catch { /* non-JSON CLI output */ }
      if (/not logged in|로그인 필요|unauthenticated/i.test(combined)) loggedIn = false;
      return {
        installed: true,
        logged_in: loggedIn,
        detail: loggedIn ? "설치됨 · 로그인됨" : `설치됨 · 로그인 필요${combined ? ` (${combined.slice(0, 80)})` : ""}`,
      };
    } catch {
      return { installed: true, logged_in: false, detail: "설치됨 · 로그인 확인 실패" };
    }
  }

  async startAuthFlow(provider: string): Promise<{ ok: boolean; flow: HubBotAuthFlow | null; subscription_clis?: HubBotSubscriptionClis; error?: string }> {
    this.expireStale();
    const spec = getHubBotProvider(provider);
    if (!spec || spec.auth_type !== "subscription" || spec.api_style !== "cli" || !spec.cli) {
      return { ok: false, flow: null, error: "이 제공업체는 구독 CLI 로그인을 지원하지 않습니다." };
    }
    for (const existing of this.flows.values()) {
      if (existing.provider === provider && !existing.done) {
        this.finishFlow(existing, "cancelled", "새 로그인을 시작해 기존 흐름을 종료했습니다.");
      }
    }
    const started = Date.now();
    const flow: ActiveFlow = {
      flow_id: randomBytes(12).toString("hex"),
      provider,
      phase: "waiting",
      authorization_url: null,
      user_code: null,
      accepts_code_paste: Boolean(spec.supports_paste_code),
      cli_installed: true,
      message: `${spec.label} 로그인을 시작하는 중…`,
      started_at: new Date(started).toISOString(),
      expires_at: new Date(started + HUBBOT_AUTH_FLOW_TTL_MS).toISOString(),
      done: false,
    };
    this.flows.set(flow.flow_id, flow);

    let proc: ReturnType<typeof Bun.spawn>;
    try {
      proc = Bun.spawn([spec.cli, ...(spec.cli_args ?? [])], {
        stdin: "pipe",
        stdout: "pipe",
        stderr: "pipe",
        env: scrubVaultEnv({ ...process.env, CI: process.env.CI ?? "1", NO_COLOR: "1" }),
      });
    } catch (error) {
      flow.cli_installed = false;
      this.finishFlow(flow, "failed", `${spec.cli} CLI를 찾을 수 없습니다. 먼저 공식 CLI를 설치해 주세요.`);
      return { ok: false, flow: this.publicFlow(flow), error: flow.message };
    }
    flow.process = proc;
    const stdin = (proc.stdin ?? null) as ActiveFlow["stdin"];
    if (stdin && typeof (stdin as unknown as { write?: unknown }).write === "function") flow.stdin = stdin;

    const allowHosts = spec.allow_hosts ?? [];
    const consume = (stream: ReadableStream<Uint8Array> | number | undefined) => {
      if (!stream || typeof stream === "number") return;
      const reader = stream.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      const pump = async () => {
        try {
          while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop() ?? "";
            for (const rawLine of lines) {
              const line = stripAnsi(rawLine).trim();
              if (!line) continue;
              if (!flow.authorization_url) {
                const url = extractAllowListedUrl(line, allowHosts);
                if (url) flow.authorization_url = url;
              }
              if (!flow.user_code) {
                const code = extractUserCode(line);
                if (code) flow.user_code = code;
              }
              if (flow.authorization_url || flow.user_code) {
                flow.message = flow.accepts_code_paste
                  ? "브라우저에서 로그인한 뒤 표시되는 코드를 붙여넣어 주세요."
                  : "브라우저에서 표시된 코드를 입력해 로그인을 완료해 주세요.";
              }
            }
          }
          const tail = stripAnsi(buffer).trim();
          if (tail) {
            if (!flow.authorization_url) {
              const url = extractAllowListedUrl(tail, allowHosts);
              if (url) flow.authorization_url = url;
            }
            if (!flow.user_code) {
              const code = extractUserCode(tail);
              if (code) flow.user_code = code;
            }
          }
        } catch { /* stream closed */ }
      };
      void pump();
    };
    consume(proc.stdout as ReadableStream<Uint8Array>);
    consume(proc.stderr as ReadableStream<Uint8Array>);

    // Give the CLI a brief moment to print the authorization URL / user code so
    // the initial /auth/start response already carries them.
    const signalDeadline = Date.now() + HUBBOT_AUTH_SIGNAL_WAIT_MS;
    while (Date.now() < signalDeadline) {
      if (flow.done) break;
      const hasUrl = Boolean(flow.authorization_url);
      const hasCode = Boolean(flow.user_code) || flow.accepts_code_paste;
      if (hasUrl && hasCode) break;
      await Bun.sleep(25);
    }

    void (async () => {
      let code: number | null = null;
      try { code = await proc.exited; } catch { code = null; }
      if (flow.done) return;
      if (code === 0) {
        this.finishFlow(flow, "succeeded", `${spec.label} 로그인 완료! HubBot이 AI 자율 모드로 전환됩니다.`);
        const config = loadHubBotConfig(this.host);
        const nextModel = config.model || spec.default_model;
        hostSetConfig(this.host, {
          provider,
          auth_type: "subscription",
          model: nextModel,
          base_url: config.base_url || spec.default_base_url,
          confirm_before_action: config.confirm_before_action,
    action_autonomy: config.action_autonomy,
    deploy_autonomy: config.deploy_autonomy,
          auto_welcome: config.auto_welcome,
          system_prompt_extra: config.system_prompt_extra,
        });
        this.probeCache = null;
      } else {
        this.finishFlow(flow, "failed", `${spec.label} 로그인이 완료되지 않았습니다 (exit ${code ?? "?"}).`);
      }
    })();

    return { ok: true, flow: this.publicFlow(flow) };
  }

  async getAuthStatus(flowId?: string, forceProbe = false): Promise<{
    flow: HubBotAuthFlow | null;
    subscription_clis: HubBotSubscriptionClis;
    active_flows: HubBotAuthFlow[];
  }> {
    this.expireStale();
    // Reads reuse the cached probe unless the caller explicitly asks to refresh.
    const clis = await this.probeSubscriptionClis(forceProbe);
    const all = Array.from(this.flows.values())
      .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
      .map((flow) => this.publicFlow(flow));
    let flow: HubBotAuthFlow | null = null;
    if (flowId) {
      const found = this.flows.get(flowId);
      flow = found ? this.publicFlow(found) : null;
    } else {
      flow = all.find((f) => f.phase === "waiting") ?? all[0] ?? null;
    }
    return { flow, subscription_clis: clis, active_flows: all.filter((f) => f.phase === "waiting") };
  }

  submitAuthCode(flowId: string, code: string): { ok: boolean; flow: HubBotAuthFlow | null; error?: string } {
    this.expireStale();
    const flow = this.flows.get((flowId ?? "").trim());
    if (!flow) return { ok: false, flow: null, error: "인증 흐름을 찾을 수 없습니다." };
    if (flow.phase !== "waiting") return { ok: false, flow: this.publicFlow(flow), error: "대기 중인 인증 흐름이 아닙니다." };
    if (!flow.accepts_code_paste || !flow.stdin) {
      return { ok: false, flow: this.publicFlow(flow), error: "이 인증 방식은 코드 붙여넣기를 지원하지 않습니다." };
    }
    const sanitized = sanitizePastedCode(code);
    if (!sanitized) return { ok: false, flow: this.publicFlow(flow), error: "코드가 비어 있습니다." };
    try {
      flow.stdin.write(`${sanitized}\n`);
      flow.stdin.flush?.();
      flow.message = "코드를 제출했습니다. 로그인 결과를 기다리는 중…";
      this.probeCache = null;
      return { ok: true, flow: this.publicFlow(flow) };
    } catch {
      return { ok: false, flow: this.publicFlow(flow), error: "코드 제출에 실패했습니다." };
    }
  }

  cancelAuthFlow(flowId: string): { ok: boolean; flow: HubBotAuthFlow | null; error?: string } {
    const flow = this.flows.get((flowId ?? "").trim());
    if (!flow) return { ok: false, flow: null, error: "인증 흐름을 찾을 수 없습니다." };
    this.finishFlow(flow, "cancelled", "로그인을 취소했습니다.");
    this.probeCache = null;
    try { flow.process?.kill("SIGTERM"); } catch { /* ignore */ }
    setTimeout(() => {
      try { flow.process?.kill("SIGKILL"); } catch { /* ignore */ }
    }, 1500).unref?.();
    return { ok: true, flow: this.publicFlow(flow) };
  }

  signOutSubscription(provider: string): { ok: boolean } {
    for (const flow of this.flows.values()) {
      if (flow.provider === provider && !flow.done) {
        this.finishFlow(flow, "cancelled", "로그아웃으로 인증 흐름을 종료했습니다.");
        try { flow.process?.kill("SIGTERM"); } catch { /* ignore */ }
      }
    }
    this.store.deleteProvider(provider);
    const config = loadHubBotConfig(this.host);
    if (config.provider === provider) {
      saveHubBotConfig(this.host, { provider: "none", auth_type: "none", model: "", clear_oauth_token: true });
    }
    this.probeCache = null;
    return { ok: true };
  }
}

function hostSetConfig(host: HubBotSettingStore, patch: Record<string, unknown>): void {
  // Spread the stored blob so CLI login never wipes the credential vault,
  // decision/frontier/fallback slots, or web search settings.
  const stored = readStoredConfig(host);
  const nextProvider = normalizeHubBotProviderId(
    asTrimmedString(typeof patch.provider === "string" ? patch.provider : stored.provider ?? "none") || "none",
  );
  const previousProvider = normalizeHubBotProviderId(asTrimmedString(stored.provider ?? "none"));
  const migratedVault = normalizeStoredProviderCredentials(stored.provider_credentials);
  const legacyKey = asTrimmedString(stored.api_key);
  const next: StoredHubBotConfig = {
    ...stored,
    ...(nextProvider !== previousProvider && legacyKey && previousProvider !== "none"
      ? {
        provider_credentials: {
          ...migratedVault,
          ...(migratedVault[previousProvider]?.api_key
            ? {}
            : {
              [previousProvider]: {
                ...(migratedVault[previousProvider] ?? {}),
                api_key: legacyKey,
                base_url: normalizeHubBotBaseUrl(asTrimmedString(stored.base_url)),
                model: asTrimmedString(stored.model).slice(0, 120),
              },
            }),
        },
        api_key: undefined,
      }
      : {}),
    provider: typeof patch.provider === "string" ? patch.provider : stored.provider,
    auth_type: typeof patch.auth_type === "string" ? patch.auth_type : stored.auth_type,
    model: typeof patch.model === "string" ? patch.model : stored.model,
    base_url: typeof patch.base_url === "string" ? patch.base_url : stored.base_url,
    confirm_before_action: typeof patch.confirm_before_action === "boolean"
      ? patch.confirm_before_action
      : stored.confirm_before_action,
    action_autonomy: normalizeHubBotActionAutonomy(patch.action_autonomy ?? stored.action_autonomy),
    deploy_autonomy: normalizeHubBotDeployAutonomy(patch.deploy_autonomy ?? stored.deploy_autonomy),
    auto_welcome: typeof patch.auto_welcome === "boolean" ? patch.auto_welcome : stored.auto_welcome,
    system_prompt_extra: typeof patch.system_prompt_extra === "string"
      ? patch.system_prompt_extra
      : stored.system_prompt_extra,
  };
  host.setSetting(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify(next));
}

// ---------------------------------------------------------------------------
// Unified completion client
// ---------------------------------------------------------------------------

export interface HubBotToolCall {
  id: string;
  name: string;
  arguments: string;
}

export interface HubBotToolSpec {
  name: string;
  description: string;
  parameters: Record<string, unknown>;
}

export interface HubBotLLMMessage {
  role: "system" | "user" | "assistant" | "tool";
  content: string;
  tool_calls?: HubBotToolCall[];
  tool_call_id?: string;
  name?: string;
}

export interface HubBotLLMResult {
  ok: boolean;
  content: string;
  tool_calls: HubBotToolCall[];
  latency_ms: number;
  error?: string;
}

export interface HubBotLLMOptions {
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
  /**
   * Per-turn cancellation. A superseded HubBot turn aborts this signal so the
   * in-flight provider request is cancelled immediately instead of lingering
   * for the full timeout and posting a stale reply later.
   */
  signal?: AbortSignal;
}

// Long generations (e.g. SVG/story requests) routinely exceed 45s while the
// provider connection itself is healthy, so the default budget is 120s.
export const HUBBOT_LLM_TIMEOUT_DEFAULT_MS = 120_000;
// Voice calls are conversational, but real turns (Rust work, long TTS/LLM
// stages) routinely run past 30s; a 30s budget aborted active turns mid-work.
// 90s keeps the Bun fallback from killing an in-progress voice turn while
// still bounding a truly stalled generation.
export const HUBBOT_VOICE_LLM_TIMEOUT_MS = 90_000;

function storedHubBotSecretValues(stored: StoredHubBotConfig): string[] {
  const out = new Set<string>();
  const add = (value: unknown) => {
    const trimmed = asTrimmedString(value);
    if (trimmed) out.add(trimmed);
  };
  add(stored.api_key);
  add(stored.decision_api_key);
  add(stored.fallback_api_key);
  add(stored.frontier_api_key);
  add(stored.firecrawl_api_key);
  add(stored.tavily_api_key);
  for (const entry of stored.fallback_models ?? []) add(entry?.api_key);
  for (const entry of Object.values(stored.provider_credentials ?? {})) add(entry?.api_key);
  return Array.from(out);
}

export function configSecrets(config: HubBotConfig, host?: HubBotSettingStore): string[] {
  const out = new Set<string>();
  const add = (value: unknown) => {
    const trimmed = asTrimmedString(value);
    if (trimmed) out.add(trimmed);
  };
  add(config.api_key);
  add(config.oauth_token);
  add(config.oauth_refresh_token);
  add(config.decision_api_key);
  add(config.fallback_api_key);
  add(config.frontier_api_key);
  add(config.firecrawl_api_key);
  add(config.tavily_api_key);
  for (const entry of config.fallback_models ?? []) add(entry.api_key);
  const vault = HUBBOT_CONFIG_VAULT.get(config);
  if (vault) {
    for (const entry of Object.values(vault)) add(entry?.api_key);
  }
  if (host) {
    for (const secret of storedHubBotSecretValues(readStoredConfig(host))) out.add(secret);
  }
  for (const secret of HUBBOT_CONFIG_KNOWN_SECRETS) out.add(secret);
  return Array.from(out);
}

/**
 * All secret values used to redact HubBot errors/logs. Reads the RAW stored
 * config vault directly so `{...config}` copies never lose WeakMap secrets.
 */
export function hubBotRustSecretValues(
  config?: HubBotConfig | null,
  host?: HubBotSettingStore | null,
): string[] {
  const out = new Set<string>();
  if (config) for (const secret of configSecrets(config)) out.add(secret);
  if (host) for (const secret of storedHubBotSecretValues(readStoredConfig(host))) out.add(secret);
  return Array.from(out);
}

async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
  fetchImpl: typeof fetch,
  signal?: AbortSignal,
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort("timeout"), timeoutMs);
  const onExternalAbort = () => {
    try { controller.abort(signal?.reason ?? "superseded"); } catch { /* already aborted */ }
  };
  if (signal) {
    if (signal.aborted) onExternalAbort();
    else signal.addEventListener("abort", onExternalAbort, { once: true });
  }
  try {
    return await fetchImpl(url, { ...init, signal: controller.signal });
  } catch (error) {
    // A superseded turn is not a timeout: surface it distinctly so the engine
    // can exit silently instead of posting a stale fallback notice.
    if (signal?.aborted) {
      throw new Error("LLM request aborted: superseded");
    }
    const name = error instanceof Error ? error.name : "";
    const message = error instanceof Error ? error.message : String(error);
    if (controller.signal.aborted || name === "AbortError" || /aborted/i.test(message)) {
      throw new Error(`LLM request timed out after ${Math.round(timeoutMs / 1000)}s (timeout)`);
    }
    throw error;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onExternalAbort);
  }
}

function joinUrl(base: string, path: string): string {
  return `${base.replace(/\/+$/, "")}/${path.replace(/^\/+/, "")}`;
}

/**
 * Resolves an Anthropic API base URL to its `/v1/messages` endpoint, matching
 * `rig-core`'s `providers/anthropic/wire.rs::normalize_base_url`:
 * trims trailing slashes, strips a single trailing `/v1/messages`, `/messages`,
 * or `/v1` suffix (case-sensitive, first match wins), then joins `v1/messages`.
 */
export function anthropicMessagesEndpoint(baseUrl: string): string {
  const trimmed = (baseUrl ?? "").trim().replace(/\/+$/, "");
  let stripped = trimmed;
  for (const suffix of ["/v1/messages", "/messages", "/v1"]) {
    if (stripped.endsWith(suffix)) {
      stripped = stripped.slice(0, -suffix.length);
      break;
    }
  }
  return joinUrl(stripped, "v1/messages");
}

function parseOpenAIToolCalls(raw: unknown): HubBotToolCall[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((entry, index) => {
    const item = (entry ?? {}) as Record<string, unknown>;
    const fn = (item.function ?? {}) as Record<string, unknown>;
    const args = fn.arguments;
    return {
      id: typeof item.id === "string" && item.id ? item.id : `call_${index}`,
      name: typeof fn.name === "string" ? fn.name : "",
      arguments: typeof args === "string" ? args : JSON.stringify(args ?? {}),
    };
  }).filter((call) => call.name);
}

function toOpenAIMessages(messages: HubBotLLMMessage[]): Array<Record<string, unknown>> {
  return messages.map((message) => {
    if (message.role === "tool") {
      return {
        role: "tool",
        tool_call_id: message.tool_call_id ?? "",
        content: message.content,
      };
    }
    if (message.role === "assistant" && message.tool_calls?.length) {
      return {
        role: "assistant",
        content: message.content || null,
        tool_calls: message.tool_calls.map((call) => ({
          id: call.id,
          type: "function",
          function: { name: call.name, arguments: call.arguments },
        })),
      };
    }
    return { role: message.role, content: message.content };
  });
}

function toAnthropicRequest(messages: HubBotLLMMessage[], tools: HubBotToolSpec[]): Record<string, unknown> {
  const system = messages.filter((m) => m.role === "system").map((m) => m.content).join("\n\n");
  const converted: Array<Record<string, unknown>> = [];
  for (const message of messages) {
    if (message.role === "system") continue;
    if (message.role === "tool") {
      converted.push({
        role: "user",
        content: [{
          type: "tool_result",
          tool_use_id: message.tool_call_id ?? "",
          content: message.content,
        }],
      });
      continue;
    }
    if (message.role === "assistant" && message.tool_calls?.length) {
      const content: Array<Record<string, unknown>> = [];
      if (message.content) content.push({ type: "text", text: message.content });
      for (const call of message.tool_calls) {
        let input: unknown = {};
        try { input = JSON.parse(call.arguments || "{}"); } catch { input = {}; }
        content.push({ type: "tool_use", id: call.id, name: call.name, input });
      }
      converted.push({ role: "assistant", content });
      continue;
    }
    converted.push({ role: message.role, content: message.content });
  }
  return {
    ...(system ? { system } : {}),
    messages: converted,
    tools: tools.map((tool) => ({
      name: tool.name,
      description: tool.description,
      input_schema: tool.parameters,
    })),
  };
}

export async function callHubBotLLM(
  config: HubBotConfig,
  messages: HubBotLLMMessage[],
  tools: HubBotToolSpec[] = [],
  opts: HubBotLLMOptions = {},
): Promise<HubBotLLMResult> {
  const started = Date.now();
  const timeoutMs = opts.timeoutMs ?? HUBBOT_LLM_TIMEOUT_DEFAULT_MS;
  const fetchImpl = opts.fetchImpl ?? fetch;
  const spec = getHubBotProvider(config.provider);
  const secrets = configSecrets(config);
  const fail = (error: string): HubBotLLMResult => ({
    ok: false,
    content: "",
    tool_calls: [],
    latency_ms: Date.now() - started,
    error: redactSecrets(error, secrets),
  });
  if (!spec || config.provider === "none") return fail("HubBot AI가 설정되지 않았습니다.");
  try {
    if (spec.api_style === "cli") {
      return await callCliRunner(config, spec, messages, started, timeoutMs, opts.signal);
    }
    if (spec.api_style === "anthropic") {
      const validation = validateHubBotUrl(config.base_url || spec.default_base_url, { provider: spec.id });
      if (!validation.ok) return fail(validation.error ?? "invalid base_url");
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        "anthropic-version": "2023-06-01",
      };
      // Anthropic accepts x-api-key for API keys; OAuth subscriptions use Bearer.
      if (config.api_key) headers["x-api-key"] = config.api_key;
      else if (config.oauth_token) headers.Authorization = `Bearer ${config.oauth_token}`;
      const response = await fetchWithTimeout(
        anthropicMessagesEndpoint(validation.url!),
        {
          method: "POST",
          headers,
          body: JSON.stringify({
            model: config.model || spec.default_model,
            max_tokens: 2048,
            ...toAnthropicRequest(messages, tools),
          }),
        },
        timeoutMs,
        fetchImpl,
        opts.signal,
      );
      if (!response.ok) {
        const text = await response.text().catch(() => "");
        return fail(`Anthropic HTTP ${response.status}${text ? `: ${text.slice(0, 400)}` : ""}`);
      }
      const payload = await response.json() as Record<string, unknown>;
      const blocks = Array.isArray(payload.content) ? payload.content as Array<Record<string, unknown>> : [];
      const text = blocks.filter((b) => b.type === "text").map((b) => String(b.text ?? "")).join("\n").trim();
      const toolCalls = blocks.filter((b) => b.type === "tool_use").map((b, index) => ({
        id: typeof b.id === "string" && b.id ? b.id : `tool_${index}`,
        name: typeof b.name === "string" ? b.name : "",
        arguments: JSON.stringify(b.input ?? {}),
      })).filter((call) => call.name);
      return { ok: true, content: text, tool_calls: toolCalls, latency_ms: Date.now() - started };
    }
    // OpenAI-compatible providers, including ollama, zai, ocx-proxy and oauth-bearer.
    const validation = validateHubBotUrl(config.base_url || spec.default_base_url, { provider: spec.id });
    if (!validation.ok) return fail(validation.error ?? "invalid base_url");
    const token = config.oauth_token || config.api_key;
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (token) headers.Authorization = `Bearer ${token}`;
    const body: Record<string, unknown> = {
      model: config.model || spec.default_model,
      messages: toOpenAIMessages(messages),
    };
    if (tools.length) {
      body.tools = tools.map((tool) => ({
        type: "function",
        function: { name: tool.name, description: tool.description, parameters: tool.parameters },
      }));
    }
    const response = await fetchWithTimeout(
      joinUrl(validation.url!, "chat/completions"),
      { method: "POST", headers, body: JSON.stringify(body) },
      timeoutMs,
      fetchImpl,
      opts.signal,
    );
    if (!response.ok) {
      const text = await response.text().catch(() => "");
      return fail(`LLM HTTP ${response.status}${text ? `: ${text.slice(0, 400)}` : ""}`);
    }
    const payload = await response.json() as Record<string, unknown>;
    const choices = Array.isArray(payload.choices) ? payload.choices as Array<Record<string, unknown>> : [];
    const message = (choices[0]?.message ?? {}) as Record<string, unknown>;
    return {
      ok: true,
      content: typeof message.content === "string" ? message.content.trim() : "",
      tool_calls: parseOpenAIToolCalls(message.tool_calls),
      latency_ms: Date.now() - started,
    };
  } catch (error) {
    return fail(error instanceof Error ? error.message : String(error));
  }
}

async function callCliRunner(
  config: HubBotConfig,
  spec: HubBotProviderSpec,
  messages: HubBotLLMMessage[],
  started: number,
  timeoutMs: number,
  signal?: AbortSignal,
): Promise<HubBotLLMResult> {
  if (!spec.cli) {
    return { ok: false, content: "", tool_calls: [], latency_ms: Date.now() - started, error: "CLI provider missing" };
  }
  if (signal?.aborted) {
    return { ok: false, content: "", tool_calls: [], latency_ms: Date.now() - started, error: "LLM request aborted: superseded" };
  }
  const prompt = messages.map((message) => {
    const role = message.role === "tool" ? `tool:${message.name ?? ""}` : message.role;
    return `### ${role.toUpperCase()}\n${message.content}`;
  }).join("\n\n");
  const args = spec.id === "claude-sub"
    ? [spec.cli, "-p", "--output-format", "json"]
    : spec.id === "chatgpt-sub"
      ? [spec.cli, "exec", "--json"]
      : [spec.cli, "-p", "--output-format", "json"];  let proc: ReturnType<typeof Bun.spawn>;
  try {
    proc = Bun.spawn(args, {
      stdin: "pipe",
      stdout: "pipe",
      stderr: "pipe",
      env: scrubVaultEnv({ ...process.env, NO_COLOR: "1" }),
    });
  } catch (error) {
    return {
      ok: false, content: "", tool_calls: [], latency_ms: Date.now() - started,
      error: redactSecrets(error instanceof Error ? error.message : String(error), configSecrets(config)),
    };
  }
  try {
    (proc.stdin as { write?: (data: string) => void } | undefined)?.write?.(`${prompt}\n`);
    (proc.stdin as { end?: () => void } | undefined)?.end?.();
  } catch { /* ignore */ }
  const result = await collectProcess(proc, timeoutMs, signal);
  if (result.code !== 0) {
    return {
      ok: false, content: "", tool_calls: [], latency_ms: Date.now() - started,
      error: redactSecrets(`CLI exit ${result.code ?? "?"}: ${(result.stderr || result.stdout).slice(0, 400)}`, configSecrets(config)),
    };
  }
  const raw = stripAnsi(result.stdout).trim();
  let content = raw;
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (typeof parsed.result === "string") content = parsed.result;
    else if (typeof parsed.text === "string") content = parsed.text;
    else if (typeof parsed.response === "string") content = parsed.response;
    else if (typeof parsed.content === "string") content = parsed.content;
    else if (Array.isArray(parsed.content)) {
      content = (parsed.content as Array<Record<string, unknown>>)
        .map((entry) => (typeof entry.text === "string" ? entry.text : ""))
        .join("\n");
    }
  } catch { /* plain text CLI response */ }
  return { ok: true, content: content.trim(), tool_calls: [], latency_ms: Date.now() - started };
}

export async function testHubBotConnection(
  host: HubBotSettingStore,
  opts: HubBotLLMOptions & { overrideConfig?: Partial<HubBotConfig> } = {},
): Promise<{
  ok: boolean;
  mode: HubBotMode;
  provider: string;
  auth_type: HubBotAuthType;
  model: string;
  latency_ms: number;
  message: string;
}> {
  const loaded = loadHubBotConfig(host);
  const storedVault = normalizeStoredProviderCredentials(readStoredConfig(host).provider_credentials);
  const override = opts.overrideConfig ?? {};
  const config: HubBotConfig = {
    ...loaded,
    ...override,
    provider: normalizeHubBotProviderId(override.provider ?? loaded.provider),
    base_url: normalizeHubBotBaseUrl(override.base_url ?? loaded.base_url),
  };
  const spec = getHubBotProvider(config.provider);
  if (spec) config.auth_type = spec.auth_type;
  // Free-tier providers (OpenCode Zen) advertise a credential-less default
  // endpoint, so a pre-save connectivity probe targets the catalog default
  // instead of degrading to builtin stage 1. Keyed providers are untouched:
  // without credentials they still report stage 1 without any network call.
  if (spec && !config.base_url && (spec.free_tier || spec.api_key_optional_for_free)) {
    config.base_url = spec.default_base_url;
  }
  if (config.provider !== loaded.provider) {
    const cred = hubBotCredentialStoreFor(host).read().providers[config.provider] ?? {};
    const savedVault = storedVault[config.provider] ?? storedVault[normalizeHubBotProviderId(config.provider)];
    const savedBaseUrl = asTrimmedString(savedVault?.base_url);
    const savedModel = asTrimmedString(savedVault?.model);
    config.base_url = normalizeHubBotBaseUrl(override.base_url ?? (savedBaseUrl || spec?.default_base_url || ""));
    config.model = override.model ?? (savedModel || spec?.default_model || "");
    if (typeof override.api_key === "string" && override.api_key.trim()) {
      config.api_key = override.api_key.trim();
    } else {
      const vaultKey = hubBotVaultApiKeyFor(storedVault, config.provider, config.base_url);
      config.api_key = vaultKey || hubBotEnvApiKeyForEndpoint(config.provider, config.base_url);
    }
    config.oauth_token = override.oauth_token ?? asTrimmedString(
      cred.oauth_token ?? (config.provider === "oauth-bearer" ? process.env.HUBBOT_OAUTH_TOKEN : ""),
    );
    config.oauth_refresh_token = "";
  } else {
    // A key/OAuth token is bound to the endpoint it was saved for: overriding
    // base_url while the provider stayed the same must drop stored credentials.
    if (comparableHubBotBaseUrl(config.base_url) !== comparableHubBotBaseUrl(loaded.base_url)) {
      if (!(typeof override.api_key === "string" && override.api_key.trim())) config.api_key = "";
      if (!(typeof override.oauth_token === "string" && override.oauth_token.trim())) config.oauth_token = "";
    }
  }
  if (
    !config.api_key
    && !(typeof override.api_key === "string" && override.api_key.trim())
  ) {
    config.api_key = hubBotVaultApiKeyFor(storedVault, config.provider, config.base_url);
  }
  if (config.provider === "openai-compat") {
    const missing: string[] = [];
    if (!config.base_url.trim()) missing.push("base_url");
    if (!config.model.trim()) missing.push("model");
    if (missing.length) {
      return {
        ok: false,
        mode: "builtin_stage1",
        provider: config.provider,
        auth_type: config.auth_type,
        model: config.model,
        latency_ms: 0,
        message: `연결 실패: openai-compat requires a non-empty ${missing.join(" and ")}`,
      };
    }
  }
  const mode = deriveHubBotMode(config);
  const started = Date.now();
  if (mode === "builtin_stage1") {
    return {
      ok: true,
      mode,
      provider: config.provider,
      auth_type: config.auth_type,
      model: config.model,
      latency_ms: 0,
      message: "기본 1단계 모드로 동작 중입니다. AI 두뇌를 연결하면 자유 대화가 가능합니다.",
    };
  }
  const result = await callHubBotLLM(
    config,
    [
      { role: "system", content: "You are a connectivity probe. Reply with exactly: OK" },
      { role: "user", content: "ping" },
    ],
    [],
    { timeoutMs: 20_000, ...opts },
  );
  return {
    ok: result.ok,
    mode,
    provider: config.provider,
    auth_type: config.auth_type,
    model: config.model,
    latency_ms: result.latency_ms || Date.now() - started,
    message: result.ok
      ? `연결 성공 (${result.latency_ms || Date.now() - started}ms)`
      : `연결 실패: ${result.error ?? "unknown error"}`,
  };
}

// ---------------------------------------------------------------------------
// Decision-model (2-tier router) provider catalog & connectivity probe
// ---------------------------------------------------------------------------

export type HubBotDecisionApiStyle = "openai" | "anthropic" | "gemini";

export interface HubBotDecisionProviderSpec {
  id: string;
  label: string;
  /** Probe wire style for the lightweight connectivity check. */
  api_style: HubBotDecisionApiStyle;
  default_base_url: string;
  default_model: string;
  needs_key: boolean;
  allow_private_http: boolean;
  description: string;
  description_en: string;
  /** Optional model catalog advertised to Web & Mobile (SSOT stays the hub). */
  models?: string[];
  /** Account signup / key issuance page (display + link only). */
  signup_url?: string;
  /** Free tier: the default endpoint answers without credentials. */
  free_tier?: boolean;
}

/**
 * Hub-owned decision provider catalog. Web and mobile carry the same table as
 * a display fallback; the hub stays the SSOT so `POST /hubbot/decision/test`
 * never depends on client-side provider spelling.
 */
export const HUBBOT_DECISION_PROVIDERS: readonly HubBotDecisionProviderSpec[] = [
  {
    id: "jev-typesafe",
    label: "TypeSafe Jev (Direct · System One)",
    api_style: "openai",
    default_base_url: "https://api.typesafe.ai/v1/systemone",
    default_model: "jev-1.13.0",
    needs_key: true,
    allow_private_http: false,
    description: "출력 토큰 0 · 네이티브 디시전",
    description_en: "Zero output tokens · native decision",
  },
  {
    id: "jev-openrouter",
    label: "TypeSafe Jev (typesafe/jev-1.14)",
    api_style: "openai",
    default_base_url: "https://openrouter.ai/api/alpha/decisions",
    default_model: "typesafe/jev-1.14",
    needs_key: true,
    allow_private_http: false,
    description: "출력 토큰 0 · 네이티브 디시전",
    description_en: "Zero output tokens · native decision",
  },
  {
    id: "google-decision",
    label: "Google Gemini Decision 2",
    api_style: "gemini",
    default_base_url: "https://generativelanguage.googleapis.com/v1beta/decisions",
    default_model: "gemini-decision-2",
    needs_key: true,
    allow_private_http: false,
    description: "출력 토큰 0 · 네이티브 디시전",
    description_en: "Zero output tokens · native decision",
  },
  {
    id: "google-flash-lite",
    label: "Google Gemini Flash-Lite",
    api_style: "openai",
    default_base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    default_model: "gemini-2.5-flash-lite",
    needs_key: true,
    allow_private_http: false,
    description: "초경량 분류",
    description_en: "Ultra-light classifier",
  },
  {
    id: "gemini",
    label: "Google Gemini",
    api_style: "gemini",
    default_base_url: "https://generativelanguage.googleapis.com/v1beta",
    default_model: "gemini-2.5-flash-lite",
    needs_key: true,
    allow_private_http: false,
    description: "초경량 분류",
    description_en: "Ultra-light classifier",
  },
  {
    id: "openai-nano",
    label: "OpenAI GPT-5 nano",
    api_style: "openai",
    default_base_url: "https://api.openai.com/v1",
    default_model: "gpt-5-nano",
    needs_key: true,
    allow_private_http: false,
    description: "초경량 분류",
    description_en: "Ultra-light classifier",
  },
  {
    id: "openai-compat",
    label: "OpenAI 호환 (클라우드)",
    api_style: "openai",
    default_base_url: "",
    default_model: "",
    needs_key: true,
    allow_private_http: false,
    description: "OpenAI 호환 클라우드 게이트웨이",
    description_en: "OpenAI-compatible cloud gateway",
  },
  {
    id: "anthropic-haiku",
    label: "Anthropic Claude Haiku",
    api_style: "anthropic",
    default_base_url: "https://api.anthropic.com",
    default_model: "claude-haiku-4-5",
    needs_key: true,
    allow_private_http: false,
    description: "초경량 분류",
    description_en: "Ultra-light classifier",
  },
  {
    id: "zai-flash",
    label: "Z.AI GLM Flash",
    api_style: "openai",
    default_base_url: "https://api.z.ai/api/coding/paas/v4",
    default_model: "glm-5.3-flash",
    needs_key: true,
    allow_private_http: false,
    description: "초경량 분류",
    description_en: "Ultra-light classifier",
  },
  {
    id: "opencode",
    label: "OpenCode Zen (jev-1.13-free)",
    api_style: "openai",
    default_base_url: "https://opencode.ai/zen/v1",
    default_model: "jev-1.13-free",
    needs_key: false,
    allow_private_http: false,
    models: ["jev-1.13-free", "jev-1.13"],
    signup_url: "https://opencode.ai/auth",
    free_tier: true,
    description: "무료 디시전 폴백 (jev-1.13-free)",
    description_en: "Free decision fallback (jev-1.13-free)",
  },
  {
    id: "ocx-proxy",
    label: "OpenCodex 게이트웨이 (ocx)",
    api_style: "openai",
    default_base_url: "http://127.0.0.1:8080/v1",
    default_model: "google/gemini-decision-2",
    needs_key: false,
    allow_private_http: true,
    description: "출력 토큰 0 · 로컬 게이트웨이",
    description_en: "Zero output tokens · local gateway",
  },
  {
    id: "local-ollaya",
    label: "로컬 Ollaya (System-1)",
    api_style: "openai",
    default_base_url: "http://127.0.0.1:11435/v1/systemone",
    default_model: "laya:multilingual",
    needs_key: false,
    allow_private_http: true,
    description: "출력 토큰 0 · 로컬 System-1 (Laya/Decima/Largha)",
    description_en: "Zero output tokens · local System-1 (Ollaya)",
  },
  {
    id: "local-ollama",
    label: "로컬 Ollama (/v1/systemone)",
    api_style: "openai",
    default_base_url: "http://127.0.0.1:11434/v1/systemone",
    default_model: "tev1:0.8b",
    needs_key: false,
    allow_private_http: true,
    description: "출력 토큰 0 · 로컬 Ollama /v1/systemone",
    description_en: "Zero output tokens · local Ollama /v1/systemone",
  },
  {
    id: "ollama",
    label: "Ollama / Custom OpenAI 호환",
    api_style: "openai",
    default_base_url: "http://127.0.0.1:11434/v1",
    default_model: "llama3.1",
    needs_key: false,
    allow_private_http: true,
    description: "직접 설정",
    description_en: "Custom setup",
  },
  {
    id: "custom-openai",
    label: "직접 입력 (OpenAI 호환)",
    api_style: "openai",
    default_base_url: "",
    default_model: "",
    needs_key: false,
    allow_private_http: true,
    description: "직접 설정",
    description_en: "Custom setup",
  },
];

const HUBBOT_DECISION_PROVIDER_ALIASES: Readonly<Record<string, string>> = Object.freeze({
  openai: "openai-nano",
  anthropic: "anthropic-haiku",
  custom: "custom-openai",
  "custom-openai-compat": "custom-openai",
  vllm: "custom-openai",
  litellm: "custom-openai",
});

const DECISION_PROVIDER_BY_ID = new Map(HUBBOT_DECISION_PROVIDERS.map((p) => [p.id, p]));

/** Never throws: unknown ids yield `null` (callers apply a generic custom spec). */
export function getHubBotDecisionProvider(id: string): HubBotDecisionProviderSpec | null {
  const raw = (id ?? "").trim().toLowerCase();
  if (!raw) return null;
  return DECISION_PROVIDER_BY_ID.get(HUBBOT_DECISION_PROVIDER_ALIASES[raw] ?? raw) ?? null;
}

/** Unknown decision provider ids degrade to a keyless OpenAI-compatible probe. */
function genericHubBotDecisionSpec(provider: string): HubBotDecisionProviderSpec {
  return {
    id: provider,
    label: provider,
    api_style: "openai",
    default_base_url: "",
    default_model: "",
    needs_key: false,
    allow_private_http: true,
    description: "직접 설정",
    description_en: "Custom setup",
  };
}

/** Strips Gemini API path suffixes down to the API root. */
function geminiApiRoot(baseUrl: string): string {
  let stripped = (baseUrl ?? "").trim().replace(/\/+$/, "");
  for (const suffix of ["/v1beta/decisions", "/v1beta/openai", "/v1beta/models", "/v1beta", "/decisions"]) {
    if (stripped.endsWith(suffix)) {
      stripped = stripped.slice(0, -suffix.length);
      break;
    }
  }
  return stripped.replace(/\/+$/, "");
}

export interface HubBotDecisionTestOverride {
  provider?: string;
  model?: string;
  base_url?: string;
  api_key?: string;
}

export interface HubBotDecisionTestResult {
  ok: boolean;
  provider: string;
  model: string;
  /** HTTP status of the decisive probe attempt (null = network error/timeout). */
  status: number | null;
  latency_ms: number;
  message: string;
  key_configured: boolean;
  verdict: string;
  confidence: number;
  local_prob: number;
  intent: string;
  error?: string;
}

/** Short connectivity-probe budget (mobile clients abort at 20s). */
export const HUBBOT_DECISION_TEST_TIMEOUT_MS = 8_000;

/**
 * One-shot decision-model connectivity probe (`POST /hubbot/decision/test`).
 *
 * Never throws and never returns a raw 404: every failure — missing key,
 * rejected base_url, endpoint 404, timeout — is a structured HTTP 200 result.
 * Raw API keys are never echoed into messages (redacted like LLM errors).
 */
export async function testHubBotDecisionConnection(
  host: HubBotSettingStore,
  opts: { override?: HubBotDecisionTestOverride; timeoutMs?: number } = {},
): Promise<HubBotDecisionTestResult> {
  const started = Date.now();
  const loaded = loadHubBotConfig(host);
  const override = opts.override ?? {};
  const timeoutMs = Math.max(1_000, Math.round(opts.timeoutMs ?? HUBBOT_DECISION_TEST_TIMEOUT_MS));
  const overrideProviderGiven = typeof override.provider === "string" && override.provider.trim() !== "";
  const provider = normalizeDecisionProviderSlug(overrideProviderGiven ? override.provider! : loaded.decision_provider);
  const spec = getHubBotDecisionProvider(provider) ?? genericHubBotDecisionSpec(provider);
  const model = (typeof override.model === "string" && override.model.trim()
    ? override.model.trim()
    : (loaded.decision_model || spec.default_model)
  ).slice(0, 120);
  const baseUrl = normalizeHubBotBaseUrl(
    typeof override.base_url === "string" && override.base_url.trim()
      ? override.base_url
      : (loaded.decision_base_url || spec.default_base_url),
  );
  const overrideKey = typeof override.api_key === "string" ? override.api_key.trim() : "";
  // The stored key belongs to the stored provider AND endpoint: never forward
  // it to a different endpoint just because the caller overrode provider/base_url.
  const storedDecisionSpec = getHubBotDecisionProvider(loaded.decision_provider);
  const storedDecisionBaseUrl = normalizeHubBotBaseUrl(
    loaded.decision_base_url || storedDecisionSpec?.default_base_url || "",
  );
  const storedKeyApplies = (!overrideProviderGiven || provider === loaded.decision_provider)
    && comparableHubBotBaseUrl(baseUrl) === comparableHubBotBaseUrl(storedDecisionBaseUrl);
  const googleDecisionTier = provider === "google-decision" ||
    (provider === "gemini" && model.toLowerCase().startsWith("gemini-decision-"));
  const envKey = googleDecisionTier ? (process.env.GEMINI_DECISION_API_KEY ?? "").trim() : "";
  const apiKey = overrideKey || (storedKeyApplies ? loaded.decision_api_key : "") || envKey;

  const finish = (
    ok: boolean,
    message: string,
    extra: { status?: number | null; latencyMs?: number; error?: string } = {},
  ): HubBotDecisionTestResult => ({
    ok,
    provider,
    model,
    status: extra.status ?? null,
    latency_ms: extra.latencyMs ?? Date.now() - started,
    message,
    key_configured: Boolean(apiKey),
    verdict: ok ? "성공" : "실패",
    confidence: ok ? 1 : 0,
    local_prob: ok ? 1 : 0,
    intent: "connectivity_probe",
    ...(extra.error !== undefined ? { error: extra.error } : {}),
  });

  if (!provider || provider === "none") {
    const message = "디시전 모델 제공자가 설정되지 않았습니다.";
    return finish(false, message, { error: message, latencyMs: 0 });
  }
  if (spec.needs_key && !apiKey) {
    const message = "API 키가 설정되지 않았습니다.";
    return finish(false, message, { error: message, latencyMs: 0 });
  }
  const validation = validateHubBotUrl(baseUrl, { allow_private_http: spec.allow_private_http });
  if (!validation.ok) {
    const message = `base_url 확인 실패: ${validation.error ?? "invalid base_url"}`;
    return finish(false, message, { error: message, latencyMs: 0 });
  }
  const probeBase = validation.url!;

  type ProbeAttempt = { url: string; init: RequestInit };
  const attempts: ProbeAttempt[] = [];
  if (spec.api_style === "gemini") {
    const headers: Record<string, string> = apiKey ? { "x-goog-api-key": apiKey } : {};
    const root = geminiApiRoot(probeBase);
    attempts.push({ url: probeBase, init: { method: "GET", headers } });
    attempts.push({ url: `${root}/v1beta/models`, init: { method: "GET", headers } });
    if (model) {
      attempts.push({
        url: `${root}/v1beta/models/${encodeURIComponent(model)}:generateContent`,
        init: {
          method: "POST",
          headers: { ...headers, "Content-Type": "application/json" },
          body: JSON.stringify({ contents: [{ parts: [{ text: "ping" }] }] }),
        },
      });
    }
  } else if (spec.api_style === "anthropic") {
    const headers: Record<string, string> = { "anthropic-version": "2023-06-01" };
    if (apiKey) headers["x-api-key"] = apiKey;
    const messagesUrl = anthropicMessagesEndpoint(probeBase);
    const modelsUrl = messagesUrl.replace(/\/messages$/, "/models");
    attempts.push({ url: modelsUrl, init: { method: "GET", headers } });
    attempts.push({
      url: messagesUrl,
      init: {
        method: "POST",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({
          model: model || spec.default_model,
          max_tokens: 1,
          messages: [{ role: "user", content: "ping" }],
        }),
      },
    });
  } else {
    const headers: Record<string, string> = { "Content-Type": "application/json" };
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
    attempts.push({
      url: joinUrl(probeBase, "models"),
      init: { method: "GET", headers: apiKey ? { Authorization: `Bearer ${apiKey}` } : {} },
    });
    attempts.push({
      url: joinUrl(probeBase, "chat/completions"),
      init: {
        method: "POST",
        headers,
        body: JSON.stringify({
          model: model || spec.default_model,
          messages: [{ role: "user", content: "ping" }],
          max_tokens: 1,
        }),
      },
    });
  }

  const secrets = [apiKey].filter(Boolean);
  let status: number | null = null;
  let lastError: string | null = null;
  for (const attempt of attempts) {
    let response: Response;
    try {
      response = await fetchWithTimeout(attempt.url, attempt.init, timeoutMs, fetch);
    } catch (error) {
      const raw = error instanceof Error ? error.message : String(error);
      lastError = /timed out/i.test(raw)
        ? `응답 시간 초과 (${Math.round(timeoutMs / 1000)}초)`
        : redactSecrets(raw, secrets);
      status = null;
      break; // Network-level failure: cascading to other endpoints cannot help.
    }
    status = response.status;
    if (response.ok) {
      return finish(true, `연결 성공 (${Date.now() - started}ms)`, { status });
    }
    const detail = await response.text().catch(() => "");
    lastError = redactSecrets(`HTTP ${response.status}${detail ? `: ${detail.slice(0, 200)}` : ""}`, secrets);
    // 404/405 only means the endpoint shape differs — try the next probe URL.
    if (response.status !== 404 && response.status !== 405) break;
  }
  const message = `연결 실패: ${lastError ?? "unknown error"}`;
  return finish(false, message, { status, error: message });
}

// ---------------------------------------------------------------------------
// Dedicated credential-only provider vault mutations
// ---------------------------------------------------------------------------

export interface HubBotProviderCredentialMutationFailure {
  ok: false;
  status: number;
  error: string;
  message?: string;
}

async function invalidateHubBotModelsCacheFor(provider: string): Promise<void> {
  clearHubBotProviderModelsCache(provider);
}

function decisionSlotMatchesVaultProvider(
  stored: StoredHubBotConfig,
  targetProvider: string,
  targetBaseUrl: string,
): boolean {
  const decisionProvider = normalizeDecisionProviderSlug(stored.decision_provider);
  if (!decisionProvider || decisionProvider === "none") return false;
  if (hubBotDecisionVaultProvider(decisionProvider) !== targetProvider) return false;
  const decisionSpec = getHubBotDecisionProvider(decisionProvider);
  const syntheticVault: Record<string, StoredHubBotProviderCredential> = {
    [targetProvider]: { api_key: "probe", base_url: targetBaseUrl },
  };
  return Boolean(hubBotDecisionVaultEntry(
    syntheticVault,
    decisionProvider,
    asTrimmedString(stored.decision_base_url),
    decisionSpec?.default_base_url ?? "",
  ));
}

function providerSlotMatchesVaultEndpoint(
  slotProviderRaw: unknown,
  slotBaseRaw: unknown,
  targetProvider: string,
  targetBaseUrl: string,
): boolean {
  const slotProvider = normalizeHubBotFallbackProvider(slotProviderRaw);
  if (slotProvider !== targetProvider) return false;
  const slotEffective = comparableHubBotBaseUrl(effectiveHubBotProviderBaseUrl(slotProvider, asTrimmedString(slotBaseRaw)));
  const targetEffective = comparableHubBotBaseUrl(effectiveHubBotProviderBaseUrl(targetProvider, targetBaseUrl));
  return Boolean(slotEffective) && slotEffective === targetEffective;
}

function propagateVaultKeyMutation(
  stored: StoredHubBotConfig,
  targetProvider: string,
  matchBaseUrl: string,
  prevVaultKey: string,
  operation: "put" | "delete",
  rebindBaseUrl = "",
): void {
  const nextMode: HubBotCredentialMode = operation === "put" ? "inherit" : "none";
  // A slot follows the vault mutation when it explicitly inherits, or when it
  // still carries a stale copy of the previous vault key. Distinct `own` keys
  // are always preserved.
  const staleCopyMatches = (key: unknown, rawMode: unknown): boolean =>
    legacyHubBotCredentialMode(rawMode, key) === "inherit"
    || (Boolean(prevVaultKey) && asTrimmedString(key) === prevVaultKey);
  // Frontier slot.
  if (
    providerSlotMatchesVaultEndpoint(stored.frontier_provider, stored.frontier_base_url, targetProvider, matchBaseUrl)
    && staleCopyMatches(stored.frontier_api_key, stored.frontier_credential_mode)
  ) {
    delete stored.frontier_api_key;
    stored.frontier_credential_mode = nextMode;
    if (operation === "put" && rebindBaseUrl) stored.frontier_base_url = rebindBaseUrl;
  }
  // Flat fallback slot.
  if (
    providerSlotMatchesVaultEndpoint(stored.fallback_provider, stored.fallback_base_url, targetProvider, matchBaseUrl)
    && staleCopyMatches(stored.fallback_api_key, stored.fallback_credential_mode)
  ) {
    delete stored.fallback_api_key;
    stored.fallback_credential_mode = nextMode;
    if (operation === "put" && rebindBaseUrl) stored.fallback_base_url = rebindBaseUrl;
  }
  // Ordered chain entries.
  if (Array.isArray(stored.fallback_models)) {
    for (const entry of stored.fallback_models) {
      if (
        entry
        && providerSlotMatchesVaultEndpoint(entry.provider, entry.base_url, targetProvider, matchBaseUrl)
        && staleCopyMatches(entry.api_key, entry.credential_mode)
      ) {
        delete entry.api_key;
        entry.credential_mode = nextMode;
        if (operation === "put" && rebindBaseUrl) entry.base_url = rebindBaseUrl;
      }
    }
  }
  // Decision slot (mapped provider semantics).
  if (
    decisionSlotMatchesVaultProvider(stored, targetProvider, matchBaseUrl)
    && staleCopyMatches(stored.decision_api_key, stored.decision_credential_mode)
  ) {
    delete stored.decision_api_key;
    stored.decision_credential_mode = nextMode;
    if (operation === "put" && rebindBaseUrl) stored.decision_base_url = rebindBaseUrl;
  }
}

export function putHubBotProviderCredential(
  host: HubBotSettingStore,
  providerRaw: string,
  input: { api_key?: unknown; base_url?: unknown },
): { ok: true } | HubBotProviderCredentialMutationFailure {
  const id = normalizeHubBotProviderId(providerRaw);
  const spec = getHubBotProvider(id);
  if (!spec || !HUBBOT_PROVIDERS.some((entry) => entry.id === id)) {
    return { ok: false, status: 400, error: "invalid_request", message: "unknown HubBot provider" };
  }
  const stored = readStoredConfig(host);
  const vault = normalizeStoredProviderCredentials(stored.provider_credentials);
  const existing = vault[id] ?? {};
  const existingBase = normalizeHubBotBaseUrl(asTrimmedString(existing.base_url));
  const rawBaseInput = typeof input.base_url === "string" ? input.base_url.trim() : "";
  let requestedBase = "";
  if (rawBaseInput) {
    const validation = validateHubBotUrl(rawBaseInput, { provider: id });
    if (!validation.ok) {
      return { ok: false, status: 400, error: "invalid_request", message: `base_url rejected: ${validation.error}` };
    }
    requestedBase = normalizeHubBotBaseUrl(validation.url ?? rawBaseInput);
  }
  const keyInput = asTrimmedString(input.api_key);
  const existingEffective = comparableHubBotBaseUrl(effectiveHubBotProviderBaseUrl(id, existingBase));
  const requestedEffective = requestedBase
    ? comparableHubBotBaseUrl(requestedBase)
    : existingEffective;
  const baseChanged = Boolean(requestedBase) && requestedEffective !== existingEffective;
  const isCompat = id === "openai-compat" || id === "anthropic-compat";
  if (isCompat && baseChanged && !keyInput) {
    return { ok: false, status: 400, error: "api_key_required_for_base_url_change" };
  }
  const prevVaultKey = asTrimmedString(existing.api_key);
  const storedPrimarySame = normalizeHubBotProviderId(asTrimmedString(stored.provider)) === id;
  const storedPrimaryBase = storedPrimarySame ? normalizeHubBotBaseUrl(asTrimmedString(stored.base_url)) : "";
  const prevEffectiveBase = existingBase
    || storedPrimaryBase
    || normalizeHubBotBaseUrl(spec.default_base_url ?? "");
  const nextBase = requestedBase
    || existingBase
    || storedPrimaryBase
    || normalizeHubBotBaseUrl(spec.default_base_url ?? "");
  let nextKey = keyInput || existing.api_key || "";
  if (baseChanged && !keyInput && !isCompat) nextKey = "";
  const nextEntry: StoredHubBotProviderCredential = {
    ...existing,
    ...(nextBase ? { base_url: nextBase } : {}),
  };
  if (nextKey) nextEntry.api_key = nextKey;
  else delete nextEntry.api_key;
  if (Object.keys(nextEntry).length) vault[id] = nextEntry;
  else delete vault[id];

  // Update primary stored credential when it targeted the PREVIOUS effective
  // endpoint (or had an empty base_url). Matching against the previous URL is
  // what lets a provider base_url + key change keep the primary in sync
  // instead of silently leaving it bound to the old endpoint/key.
  if (storedPrimarySame) {
    const primaryMatchesPrevious = providerSlotMatchesVaultEndpoint(
      stored.provider,
      stored.base_url,
      id,
      prevEffectiveBase,
    ) || !asTrimmedString(stored.base_url);
    if (primaryMatchesPrevious) {
      if (nextKey) stored.api_key = nextKey;
      else delete stored.api_key;
      if (requestedBase) stored.base_url = nextBase;
    }
  }
  propagateVaultKeyMutation(
    stored,
    id,
    prevEffectiveBase,
    prevVaultKey,
    "put",
    requestedBase ? nextBase : "",
  );
  stored.provider_credentials = Object.keys(vault).length ? vault : undefined;
  host.setSetting(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify(stored));
  void invalidateHubBotModelsCacheFor(id);
  return { ok: true };
}

export function deleteHubBotProviderCredential(
  host: HubBotSettingStore,
  providerRaw: string,
): { ok: true } | HubBotProviderCredentialMutationFailure {
  const id = normalizeHubBotProviderId(providerRaw);
  const spec = getHubBotProvider(id);
  if (!spec || !HUBBOT_PROVIDERS.some((entry) => entry.id === id)) {
    return { ok: false, status: 400, error: "invalid_request", message: "unknown HubBot provider" };
  }
  const stored = readStoredConfig(host);
  const vault = normalizeStoredProviderCredentials(stored.provider_credentials);
  const existing = vault[id] ?? {};
  const prevVaultKey = asTrimmedString(existing.api_key);
  const existingBase = normalizeHubBotBaseUrl(asTrimmedString(existing.base_url));
  const storedPrimarySame = normalizeHubBotProviderId(asTrimmedString(stored.provider)) === id;
  const storedPrimaryBase = storedPrimarySame ? normalizeHubBotBaseUrl(asTrimmedString(stored.base_url)) : "";
  const prevEffectiveBase = existingBase
    || storedPrimaryBase
    || normalizeHubBotBaseUrl(spec.default_base_url ?? "");
  const nextEntry: StoredHubBotProviderCredential = { ...existing };
  delete nextEntry.api_key;
  if (Object.keys(nextEntry).length) vault[id] = nextEntry;
  else delete vault[id];
  if (storedPrimarySame) {
    if (
      providerSlotMatchesVaultEndpoint(stored.provider, stored.base_url, id, prevEffectiveBase)
      || !asTrimmedString(stored.base_url)
    ) {
      delete stored.api_key;
    }
  }
  propagateVaultKeyMutation(stored, id, prevEffectiveBase, prevVaultKey, "delete");
  stored.provider_credentials = Object.keys(vault).length ? vault : undefined;
  host.setSetting(HUBBOT_CONFIG_SETTING_KEY, JSON.stringify(stored));
  void invalidateHubBotModelsCacheFor(id);
  return { ok: true };
}

// ---------------------------------------------------------------------------
// Hardened provider model discovery (`GET /api/hubbot/models`)
// ---------------------------------------------------------------------------

const HUBBOT_MODELS_CACHE_TTL_MS = 5 * 60_000;
const HUBBOT_MODELS_TIMEOUT_MS = 6_000;
const HUBBOT_MODELS_MAX_BODY_BYTES = 512 * 1024;
const HUBBOT_MODELS_MAX_ITEMS = 200;
export type HubBotModelsLiveError =
  | "timeout"
  | "http_error"
  | "redirect_blocked"
  | "ssrf_blocked"
  | "invalid_json"
  | "network_error"
  | "response_too_large";
export interface HubBotModelOption {
  id: string;
  label: string;
  /** Advertised reasoning levels for this provider + model (SSOT preset). */
  reasoning_levels?: string[];
}
export interface HubBotProviderModelsResult {
  ok: true;
  provider: string;
  source: "live" | "catalog";
  models: HubBotModelOption[];
  live_error?: HubBotModelsLiveError;
}

const hubBotModelsCache = new Map<string, {
  expiresAt: number;
  provider: string;
  models: HubBotModelOption[];
  source: "live" | "catalog";
  live_error?: HubBotModelsLiveError;
}>();

export function clearHubBotProviderModelsCache(provider?: string): void {
  if (!provider) {
    hubBotModelsCache.clear();
    return;
  }
  const normalized = normalizeHubBotProviderId(provider);
  for (const [key, entry] of hubBotModelsCache) {
    if (entry.provider === normalized || key.startsWith(`${normalized}\u0000`)) {
      hubBotModelsCache.delete(key);
    }
  }
}

function modelsApiKeyHash(apiKey: string): string {
  if (!apiKey) return "none";
  return createHash("sha256").update(apiKey).digest("hex").slice(0, 16);
}

function modelIdLabel(id: string): HubBotModelOption {
  return { id, label: id };
}

function curatedHubBotModels(spec: HubBotProviderSpec): HubBotModelOption[] {
  const ids = new Set<string>();
  if (spec.default_model) ids.add(spec.default_model);
  for (const model of spec.models ?? []) if (model) ids.add(model);
  return Array.from(ids).map(modelIdLabel);
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function extractCodexReasoningLevels(raw: unknown): string[] | undefined {
  if (!Array.isArray(raw)) return undefined;
  const levels = new Set<string>(["auto"]);
  for (const item of raw) {
    const level = typeof item === "string"
      ? asTrimmedString(item).toLowerCase()
      : isPlainRecord(item)
        ? asTrimmedString(item.effort).toLowerCase()
        : "";
    if (level) levels.add(level);
  }
  return levels.size > 1 ? Array.from(levels) : undefined;
}

function readLocalCodexModels(): HubBotModelOption[] {
  const codexHome = process.env.CODEX_HOME?.trim() || join(homedir(), ".codex");
  const cachePath = join(codexHome, "models_cache.json");
  let parsed: unknown;
  try {
    if (!existsSync(cachePath)) return [];
    parsed = JSON.parse(readFileSync(cachePath, "utf8"));
  } catch {
    return [];
  }
  const models = isPlainRecord(parsed) && Array.isArray(parsed.models) ? parsed.models : [];
  const hasVisibility = models.some(
    (entry) => isPlainRecord(entry) && typeof entry.visibility === "string" && entry.visibility.trim() !== "",
  );
  const out: HubBotModelOption[] = [];
  const seen = new Set<string>();
  for (const entry of models) {
    if (!isPlainRecord(entry)) continue;
    const id = asTrimmedString(entry.slug) || asTrimmedString(entry.id);
    if (!id || id.includes("/") || seen.has(id)) continue;
    const visibility = asTrimmedString(entry.visibility).toLowerCase();
    if (hasVisibility ? visibility !== "list" : visibility === "hide") continue;
    seen.add(id);
    const label = asTrimmedString(entry.display_name) || id;
    const reasoning_levels = extractCodexReasoningLevels(entry.supported_reasoning_levels);
    out.push({
      id,
      label,
      ...(reasoning_levels ? { reasoning_levels } : {}),
    });
  }
  return out;
}

export const HUBBOT_MODEL_CATALOG_CACHE_KEY = "hubbot_model_catalog_cache";
const HUBBOT_MODEL_CATALOG_REFRESH_DEFAULT_MS = 6 * 60 * 60 * 1000;
const HUBBOT_MODEL_CATALOG_REFRESH_MIN_MS = 60 * 1000;

export interface HubBotModelCatalogCacheEntry {
  updated_at: string;
  source: "cli_cache" | "catalog";
  models: HubBotModelOption[];
}

function isCliSubscriptionProvider(spec: HubBotProviderSpec): boolean {
  return spec.api_style === "cli" || (spec.auth_type === "subscription" && spec.api_style !== "openai");
}

function normalizeCachedModelOptions(raw: unknown): HubBotModelOption[] {
  if (!Array.isArray(raw)) return [];
  const out: HubBotModelOption[] = [];
  const seen = new Set<string>();
  for (const item of raw) {
    if (!isPlainRecord(item)) continue;
    const id = asTrimmedString(item.id);
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const label = asTrimmedString(item.label) || id;
    const rawLevels = Array.isArray(item.reasoning_levels)
      ? item.reasoning_levels.map((level) => asTrimmedString(level)).filter(Boolean)
      : [];
    out.push({
      id,
      label,
      ...(rawLevels.length > 0 ? { reasoning_levels: rawLevels } : {}),
    });
  }
  return out;
}

function readHubBotModelCatalogCache(host: HubBotSettingStore): Record<string, HubBotModelCatalogCacheEntry> {
  const raw = host.getSetting(HUBBOT_MODEL_CATALOG_CACHE_KEY);
  if (!raw) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  if (!isPlainRecord(parsed)) return {};
  const out: Record<string, HubBotModelCatalogCacheEntry> = {};
  for (const [providerId, entry] of Object.entries(parsed)) {
    if (!isPlainRecord(entry)) continue;
    const models = normalizeCachedModelOptions(entry.models);
    if (models.length === 0) continue;
    const source = entry.source === "cli_cache" ? "cli_cache" : "catalog";
    const updated_at = asTrimmedString(entry.updated_at);
    out[providerId] = { updated_at, source, models };
  }
  return out;
}

function writeHubBotModelCatalogCache(
  host: HubBotSettingStore,
  cache: Record<string, HubBotModelCatalogCacheEntry>,
): void {
  host.setSetting(HUBBOT_MODEL_CATALOG_CACHE_KEY, JSON.stringify(cache));
}

export function refreshSubscriptionModelCatalogs(
  host: HubBotSettingStore,
): Record<string, { updated_at: string; count: number }> {
  const cache = readHubBotModelCatalogCache(host);
  const now = new Date().toISOString();
  const summary: Record<string, { updated_at: string; count: number }> = {};

  // Never make external HTTP calls or transmit OAuth tokens here.
  for (const spec of HUBBOT_PROVIDERS) {
    if (!isCliSubscriptionProvider(spec)) continue;
    if (spec.id === "chatgpt-sub") {
      const localCodexModels = readLocalCodexModels();
      if (localCodexModels.length > 0) {
        cache[spec.id] = {
          updated_at: now,
          source: "cli_cache",
          models: localCodexModels,
        };
      } else if (!cache[spec.id] || cache[spec.id].models.length === 0) {
        cache[spec.id] = {
          updated_at: now,
          source: "catalog",
          models: curatedHubBotModels(spec),
        };
      }
    } else {
      cache[spec.id] = {
        updated_at: now,
        source: "catalog",
        models: curatedHubBotModels(spec),
      };
    }
    summary[spec.id] = {
      updated_at: cache[spec.id].updated_at,
      count: cache[spec.id].models.length,
    };
  }

  writeHubBotModelCatalogCache(host, cache);
  return summary;
}

export function startHubBotModelCatalogRefresher(
  host: HubBotSettingStore,
  opts: { intervalMs?: number } = {},
): {
  stop(): void;
  refreshNow(): Record<string, { updated_at: string; count: number }>;
} {
  const envRaw = Number(process.env.CLAUDE_PEERS_MODEL_CATALOG_REFRESH_MS);
  const requested = Number.isFinite(opts.intervalMs) && (opts.intervalMs as number) > 0
    ? Number(opts.intervalMs)
    : (Number.isFinite(envRaw) && envRaw > 0 ? envRaw : HUBBOT_MODEL_CATALOG_REFRESH_DEFAULT_MS);
  const intervalMs = Math.max(HUBBOT_MODEL_CATALOG_REFRESH_MIN_MS, Math.floor(requested));

  const refreshNow = (): Record<string, { updated_at: string; count: number }> => {
    try {
      return refreshSubscriptionModelCatalogs(host);
    } catch {
      return {};
    }
  };

  let stopped = false;
  const initialTimer = setTimeout(() => {
    if (!stopped) refreshNow();
  }, 0);
  initialTimer.unref?.();

  const intervalTimer = setInterval(() => {
    if (!stopped) refreshNow();
  }, intervalMs);
  intervalTimer.unref?.();

  return {
    stop(): void {
      if (stopped) return;
      stopped = true;
      clearTimeout(initialTimer);
      clearInterval(intervalTimer);
    },
    refreshNow,
  };
}

function mergeHubBotModels(
  provider: string,
  saved: readonly string[],
  defaults: readonly HubBotModelOption[],
  live: readonly HubBotModelOption[],
): HubBotModelOption[] {
  const out: HubBotModelOption[] = [];
  const seen = new Map<string, number>();
  const add = (item: HubBotModelOption) => {
    const id = asTrimmedString(item.id);
    if (!id) return;
    const existingIdx = seen.get(id);
    if (existingIdx !== undefined) {
      const existing = out[existingIdx];
      const nextLabel = asTrimmedString(item.label);
      if (existing.label === id && nextLabel && nextLabel !== id) {
        existing.label = nextLabel;
      }
      if (item.reasoning_levels?.length && (!existing.reasoning_levels || existing.reasoning_levels.length <= 1)) {
        existing.reasoning_levels = [...item.reasoning_levels];
      }
      return;
    }
    if (out.length >= HUBBOT_MODELS_MAX_ITEMS) return;
    seen.set(id, out.length);
    out.push({
      id,
      label: asTrimmedString(item.label) || id,
      reasoning_levels: item.reasoning_levels?.length
        ? [...item.reasoning_levels]
        : [...resolveHubBotModelReasoningPreset(provider, id).levels],
    });
  };
  for (const id of saved) if (asTrimmedString(id)) add(modelIdLabel(asTrimmedString(id)));
  for (const item of defaults) add(item);
  for (const item of live) add(item);
  return out;
}

class HubBotModelsBlockedError extends Error {}

function isBlockedMetadataHostOrIp(rawHost: string): boolean {
  const host = rawHost.trim().toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
  if (!host) return true;
  if (host === "metadata" || host === "metadata.google.internal") return true;
  if (host === "0.0.0.0" || host === "::") return true;
  if (host === "fd00:ec2::254") return true;
  if (host === "192.0.0.192") return true;
  if (/^fe80:/.test(host)) return true;
  if (/^169\.254\./.test(host)) return true;
  if (/^192\.0\.0\./.test(host)) return true;
  // IPv4-mapped IPv6 metadata/link-local forms (`::ffff:169.254.169.254`,
  // `[::ffff:a9fe:a9fe]`).
  const mapped = /^::ffff:(\d{1,3}(?:\.\d{1,3}){3})$/.exec(host);
  if (mapped) return isBlockedMetadataHostOrIp(mapped[1]);
  if (host.includes(":")) {
    const words = parseIpv6Words(host);
    if (words) {
      if (words.every((word, index) => index >= 6 || word === 0) && (words[5] === 0xffff || words[5] === 0)) {
        const a = (words[6] >> 8) & 0xff;
        const b = words[6] & 0xff;
        const c = (words[7] >> 8) & 0xff;
        const d = words[7] & 0xff;
        const dotted = `${a}.${b}.${c}.${d}`;
        if (isBlockedMetadataHostOrIp(dotted)) return true;
      }
      if (words[0] === 0xfe80 || (words[0] & 0xffc0) === 0xfe80) return true;
      if (
        words[0] === 0xfd00 && words[1] === 0x0ec2
        && words[2] === 0 && words[3] === 0 && words[4] === 0 && words[5] === 0 && words[6] === 0 && words[7] === 0x0254
      ) {
        return true;
      }
    }
  }
  return false;
}

async function resolveHubBotModelsTarget(
  rawUrl: string,
  opts: { allowPrivateNetwork: boolean },
): Promise<{ url: URL; address: string; family: 4 | 6 }> {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new HubBotModelsBlockedError("invalid_url");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new HubBotModelsBlockedError("invalid_scheme");
  }
  if (parsed.username || parsed.password) throw new HubBotModelsBlockedError("credentials_in_url");
  const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
  if (!host || isBlockedMetadataHostOrIp(host)) throw new HubBotModelsBlockedError("metadata_or_link_local");
  const isLiteral = /^[\d.]+$/.test(host) || host.includes(":");
  if (isLiteral) {
    if (isBlockedMetadataHostOrIp(host)) throw new HubBotModelsBlockedError("metadata_or_link_local");
    if (!opts.allowPrivateNetwork && isPrivateIp(host)) throw new HubBotModelsBlockedError("private");
    const family: 4 | 6 = host.includes(":") ? 6 : 4;
    return { url: parsed, address: host, family };
  }
  const addrs = await dnsLookup(host, { all: true }).catch(() => []);
  if (!addrs.length) throw new HubBotModelsBlockedError("unknown_host");
  if (addrs.some((entry) => isBlockedMetadataHostOrIp(entry.address))) {
    throw new HubBotModelsBlockedError("metadata_or_link_local");
  }
  if (!opts.allowPrivateNetwork && addrs.some((entry) => isPrivateIp(entry.address))) {
    throw new HubBotModelsBlockedError("private");
  }
  const entry = addrs[0];
  return { url: parsed, address: entry.address, family: entry.family === 6 ? 6 : 4 };
}

function hubBotModelsEndpoint(provider: string, spec: HubBotProviderSpec, baseUrl: string): {
  url: string;
  headers: Record<string, string>;
  style: "openai" | "anthropic" | "gemini" | "ollama";
  fallbackUrl?: string;
} {
  const base = normalizeHubBotBaseUrl(baseUrl);
  if (provider === "ollama") {
    const root = base.replace(/\/v1(?:\/.*)?$/i, "").replace(/\/+$/, "");
    return { url: joinUrl(root, "api/tags"), headers: {}, style: "ollama", fallbackUrl: joinUrl(root || base, "v1/models") };
  }
  if (spec.api_style === "gemini" || provider === "gemini") {
    const root = geminiApiRoot(base);
    return { url: joinUrl(root, "v1beta/models"), headers: {}, style: "gemini" };
  }
  if (spec.api_style === "anthropic") {
    const root = base.replace(/\/(?:v1\/messages|messages|v1)$/i, "").replace(/\/+$/, "");
    return { url: joinUrl(root, "v1/models"), headers: { "anthropic-version": "2023-06-01" }, style: "anthropic" };
  }
  return { url: joinUrl(base, "models"), headers: {}, style: "openai" };
}

function hubBotModelsRequestHeaders(
  style: "openai" | "anthropic" | "gemini" | "ollama",
  provider: string,
  apiKey: string,
): Record<string, string> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (style === "openai") {
    if (apiKey) headers.Authorization = `Bearer ${apiKey}`;
  } else if (style === "anthropic") {
    if (apiKey) headers["x-api-key"] = apiKey;
  } else if (style === "gemini") {
    if (apiKey) headers["x-goog-api-key"] = apiKey;
  } else if (style === "ollama") {
    if (apiKey && provider !== "ollama") headers.Authorization = `Bearer ${apiKey}`;
  }
  return headers;
}

async function fetchHubBotModelsOnce(
  rawUrl: string,
  headers: Record<string, string>,
  opts: { allowPrivateNetwork: boolean },
): Promise<{ status: number; body: string } | { error: HubBotModelsLiveError }> {
  let target: { url: URL; address: string; family: 4 | 6 };
  try {
    target = await resolveHubBotModelsTarget(rawUrl, opts);
  } catch (error) {
    if (error instanceof HubBotModelsBlockedError) return { error: "ssrf_blocked" };
    return { error: "network_error" };
  }
  return await new Promise((resolve) => {
    const isHttps = target.url.protocol === "https:";
    const mod = isHttps ? https : http;
    const hostname = target.url.hostname.replace(/^\[|\]$/g, "");
    const port = target.url.port ? Number(target.url.port) : (isHttps ? 443 : 80);
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const finish = (result: { status: number; body: string } | { error: HubBotModelsLiveError }) => {
      if (settled) return;
      settled = true;
      if (timer) clearTimeout(timer);
      resolve(result);
    };
    let req: http.ClientRequest;
    timer = setTimeout(() => {
      try { req?.destroy(); } catch { /* ignore */ }
      finish({ error: "timeout" });
    }, HUBBOT_MODELS_TIMEOUT_MS);
    try {
      req = mod.request(
        {
          method: "GET",
          hostname,
          port,
          path: target.url.pathname + target.url.search,
          headers: { ...headers, Host: target.url.host, "Accept-Encoding": "identity" },
          lookup: createPinnedLookup(target.address, target.family) as any,
          ...(isHttps ? { servername: hostname } : {}),
        },
        (res) => {
          const status = res.statusCode ?? 0;
          if (status >= 300 && status < 400) {
            res.resume();
            finish({ error: "redirect_blocked" });
            try { req.destroy(); } catch { /* ignore */ }
            return;
          }
          if (status < 200 || status >= 300) {
            res.resume();
            finish({ error: "http_error" });
            return;
          }
          const chunks: Buffer[] = [];
          let total = 0;
          let tooLarge = false;
          res.on("data", (chunk: Buffer | string) => {
            if (settled) return;
            const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
            total += buf.length;
            if (total > HUBBOT_MODELS_MAX_BODY_BYTES) {
              tooLarge = true;
              res.destroy();
              finish({ error: "response_too_large" });
              return;
            }
            chunks.push(buf);
          });
          res.on("end", () => {
            if (tooLarge) return;
            finish({ status, body: Buffer.concat(chunks).toString("utf-8") });
          });
          res.on("error", () => finish({ error: "network_error" }));
        },
      );
      req.on("error", () => finish({ error: "network_error" }));
      req.end();
    } catch {
      finish({ error: "network_error" });
    }
  });
}

function parseHubBotModelsResponse(
  style: "openai" | "anthropic" | "gemini" | "ollama",
  rawBody: string,
): HubBotModelOption[] | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawBody);
  } catch {
    return null;
  }
  const body = parsed && typeof parsed === "object" ? parsed as Record<string, unknown> : {};
  const out: HubBotModelOption[] = [];
  const push = (id: unknown) => {
    const value = asTrimmedString(id);
    if (value) out.push(modelIdLabel(value));
  };
  if (style === "gemini") {
    const models = Array.isArray(body.models) ? body.models : [];
    for (const item of models) {
      if (!item || typeof item !== "object") continue;
      const entry = item as Record<string, unknown>;
      const methods = entry.supportedGenerationMethods;
      if (Array.isArray(methods) && !methods.includes("generateContent")) continue;
      const name = asTrimmedString(entry.name).replace(/^models\//, "");
      push(name);
    }
    return out;
  }
  if (style === "ollama") {
    const models = Array.isArray(body.models) ? body.models : [];
    for (const item of models) {
      if (item && typeof item === "object") push((item as Record<string, unknown>).name);
    }
    return out;
  }
  if (Array.isArray(body.data)) {
    for (const item of body.data) {
      if (item && typeof item === "object") {
        const entry = item as Record<string, unknown>;
        push(entry.id ?? entry.name);
      } else if (typeof item === "string") {
        push(item);
      }
    }
    return out;
  }
  if (Array.isArray(body.models)) {
    for (const item of body.models) {
      if (item && typeof item === "object") {
        const entry = item as Record<string, unknown>;
        push(entry.id ?? entry.name);
      } else if (typeof item === "string") {
        push(item);
      }
    }
    return out;
  }
  return [];
}

function hubBotModelsSlotConfig(
  config: HubBotConfig,
  slot: string,
  provider: string,
): { provider: string; baseUrl: string; apiKey: string; savedModels: string[] } | null {
  const normalizedSlot = slot.trim().toLowerCase();
  if (normalizedSlot === "frontier" && config.frontier_provider === provider) {
    return {
      provider,
      baseUrl: config.frontier_base_url,
      apiKey: config.frontier_api_key,
      savedModels: [config.frontier_model].filter(Boolean),
    };
  }
  if (normalizedSlot === "fallback" && config.fallback_provider === provider) {
    return {
      provider,
      baseUrl: config.fallback_base_url,
      apiKey: config.fallback_api_key,
      savedModels: [
        config.fallback_model,
        ...config.fallback_models.filter((entry) => entry.provider === provider).map((entry) => entry.model),
      ].filter(Boolean),
    };
  }
  if (normalizedSlot === "decision" && hubBotDecisionVaultProvider(config.decision_provider) === provider) {
    return {
      provider,
      baseUrl: config.decision_base_url,
      apiKey: config.decision_api_key,
      savedModels: [config.decision_model].filter(Boolean),
    };
  }
  if ((normalizedSlot === "primary" || !normalizedSlot) && config.provider === provider) {
    return {
      provider,
      baseUrl: config.base_url,
      apiKey: config.api_key,
      savedModels: [config.model].filter(Boolean),
    };
  }
  return null;
}

export async function listHubBotProviderModels(
  host: HubBotSettingStore,
  providerRaw: string,
  opts: { slot?: string; refresh?: boolean } = {},
): Promise<HubBotProviderModelsResult> {
  const provider = normalizeHubBotProviderId(providerRaw);
  const spec = getHubBotProvider(provider);
  if (!spec || !HUBBOT_PROVIDERS.some((entry) => entry.id === provider)) {
    throw new RequestValidationError("unknown HubBot provider");
  }
  const config = loadHubBotConfig(host);
  const stored = readStoredConfig(host);
  const vault = normalizeStoredProviderCredentials(stored.provider_credentials);
  const vaultEntry = hubBotVaultEntryFor(vault, provider);
  const defaults = curatedHubBotModels(spec);
  const slot = opts.slot ?? "";
  const slotConfig = slot ? hubBotModelsSlotConfig(config, slot, provider) : null;

  let savedModels: string[] = [];
  if (slotConfig) {
    savedModels = slotConfig.savedModels;
  } else {
    if (config.provider === provider) savedModels.push(config.model);
    if (config.frontier_provider === provider) savedModels.push(config.frontier_model);
    if (config.fallback_provider === provider) savedModels.push(config.fallback_model);
    for (const entry of config.fallback_models) {
      if (entry.provider === provider) savedModels.push(entry.model);
    }
    if (hubBotDecisionVaultProvider(config.decision_provider) === provider) savedModels.push(config.decision_model);
    const savedVaultModel = asTrimmedString(vaultEntry?.model);
    if (savedVaultModel) savedModels.push(savedVaultModel);
  }
  savedModels = savedModels.map((item) => asTrimmedString(item)).filter(Boolean);

  let baseUrl = "";
  let apiKey = "";
  if (slotConfig) {
    baseUrl = normalizeHubBotBaseUrl(slotConfig.baseUrl);
    apiKey = asTrimmedString(slotConfig.apiKey);
  }
  if (!baseUrl) {
    baseUrl = normalizeHubBotBaseUrl(asTrimmedString(vaultEntry?.base_url));
  }
  if (!baseUrl) baseUrl = normalizeHubBotBaseUrl(spec.default_base_url ?? "");
  if (!apiKey) {
    apiKey = hubBotVaultApiKeyFor(vault, provider, baseUrl);
  }
  if (!apiKey && config.provider === provider && config.base_url && comparableHubBotBaseUrl(config.base_url) === comparableHubBotBaseUrl(baseUrl)) {
    apiKey = config.api_key;
  }

  // CLI/subscription OAuth providers never ship their token to external URLs.
  if (isCliSubscriptionProvider(spec)) {
    const persisted = readHubBotModelCatalogCache(host);
    const cachedModels = persisted[provider]?.models ?? [];
    let discovered: HubBotModelOption[] = cachedModels;

    if (provider === "chatgpt-sub") {
      const localCodexModels = readLocalCodexModels();
      if (localCodexModels.length > 0) {
        discovered = localCodexModels;
        if (opts.refresh) {
          try {
            persisted[provider] = {
              updated_at: new Date().toISOString(),
              source: "cli_cache",
              models: localCodexModels,
            };
            writeHubBotModelCatalogCache(host, persisted);
          } catch {
            // Read-only / transient store errors must not break model listing.
          }
        }
      }
    } else if (opts.refresh) {
      try {
        persisted[provider] = {
          updated_at: new Date().toISOString(),
          source: "catalog",
          models: defaults,
        };
        writeHubBotModelCatalogCache(host, persisted);
      } catch {
        // Read-only / transient store errors must not break model listing.
      }
    }

    return {
      ok: true,
      provider,
      source: "catalog",
      models: mergeHubBotModels(provider, savedModels, defaults, discovered),
    };
  }
  if (provider === "oauth-bearer") {
    return {
      ok: true,
      provider,
      source: "catalog",
      models: mergeHubBotModels(provider, savedModels, defaults, []),
    };
  }
  if (!baseUrl) {
    return { ok: true, provider, source: "catalog", models: mergeHubBotModels(provider, savedModels, defaults, []) };
  }
  if (!apiKey && spec.requires_api_key) {
    return { ok: true, provider, source: "catalog", models: mergeHubBotModels(provider, savedModels, defaults, []) };
  }

  const cacheKey = `${provider}\u0000${comparableHubBotBaseUrl(baseUrl)}\u0000${modelsApiKeyHash(apiKey)}`;
  const cached = hubBotModelsCache.get(cacheKey);
  if (!opts.refresh && cached && cached.expiresAt > Date.now()) {
    return {
      ok: true,
      provider,
      source: cached.source,
      models: cached.models.map((item) => ({ ...item })),
      ...(cached.live_error ? { live_error: cached.live_error } : {}),
    };
  }

  const endpoint = hubBotModelsEndpoint(provider, spec, baseUrl);
  const headers = {
    ...endpoint.headers,
    ...hubBotModelsRequestHeaders(endpoint.style, provider, apiKey),
  };
  const allowPrivateNetwork = provider === "ollama"
    || provider === "ocx-proxy"
    || process.env.CLAUDE_PEERS_ALLOW_PRIVATE_HUBBOT_MODELS === "1";
  let response = await fetchHubBotModelsOnce(endpoint.url, headers, { allowPrivateNetwork });
  if ("error" in response && provider === "ollama" && endpoint.fallbackUrl) {
    const fallback = await fetchHubBotModelsOnce(endpoint.fallbackUrl, headers, { allowPrivateNetwork });
    if (!("error" in fallback) || fallback.error !== "redirect_blocked") response = fallback;
  }
  let result: HubBotProviderModelsResult;
  if ("error" in response) {
    result = {
      ok: true,
      provider,
      source: "catalog",
      models: mergeHubBotModels(provider, savedModels, defaults, []),
      live_error: response.error,
    };
  } else if ("status" in response) {
    const parsed = parseHubBotModelsResponse(endpoint.style, response.body);
    if (parsed === null) {
      result = {
        ok: true,
        provider,
        source: "catalog",
        models: mergeHubBotModels(provider, savedModels, defaults, []),
        live_error: "invalid_json",
      };
    } else {
      result = {
        ok: true,
        provider,
        source: "live",
        models: mergeHubBotModels(provider, savedModels, defaults, parsed),
      };
    }
  } else {
    result = {
      ok: true,
      provider,
      source: "catalog",
      models: mergeHubBotModels(provider, savedModels, defaults, []),
      live_error: "network_error",
    };
  }
  hubBotModelsCache.set(cacheKey, {
    expiresAt: Date.now() + HUBBOT_MODELS_CACHE_TTL_MS,
    provider,
    models: result.models,
    source: result.source,
    ...(result.live_error ? { live_error: result.live_error } : {}),
  });
  return result;
}
