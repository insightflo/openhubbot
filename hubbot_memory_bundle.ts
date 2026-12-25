/**
 * Portable HubBot shared-memory bundle (export / import), pure helpers only.
 *
 * Export withholds any row carrying a secret or PII and drops hub-local fields.
 * Import is allowlist-based, additive (never overwrites) and never trusts the
 * source hub's `verified` flag. The broker owns auth, HTTP and persistence.
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import { createHash } from "node:crypto";
import {
  MEMORY_KINDS,
  isDefaultSharedMemory,
  type HubBotMemoryKind,
  type SharedMemoryCard,
  type SharedMemoryInput,
} from "./hubbot_ops";

export const MEMORY_BUNDLE_SCHEMA_VERSION = 1;
export const MEMORY_BUNDLE_MAX_BYTES = 256 * 1024;
export const MEMORY_BUNDLE_MAX_ITEMS = 200;

type ScanFn = (text: string) => string | null;
type PoisonFn = (memory: { title: string; rule: string; evidence: string }) => unknown;
type MemoryIdentity = { kind?: string; scope?: string; title: string };

function memoryIdentity(memory: MemoryIdentity): string {
  return `${memory.kind ?? "rule"}|${(memory.scope ?? "global").trim().toLowerCase()}|${memory.title.trim().toLowerCase()}`;
}

export function computeMemoryExportKey(memory: MemoryIdentity): string {
  return createHash("sha256").update(memoryIdentity(memory)).digest("hex");
}

/** First secret/PII reason code across every free-text field, or `null`. */
function scanFields(
  memory: { title: string; rule: string; evidence?: string; scope: string; source_bot?: string; tags: string[]; coupled_tags?: string[] },
  detect: ScanFn,
): string | null {
  const values = [
    memory.title,
    memory.rule,
    memory.evidence ?? "",
    memory.scope,
    memory.source_bot ?? "",
    ...memory.tags,
    ...(memory.coupled_tags ?? []),
  ];
  for (const value of values) {
    const finding = detect(value);
    if (finding) return finding;
  }
  return null;
}

export function exportMemoryBundle(
  memories: SharedMemoryCard[],
  opts: {
    detectSecretOrPii: ScanFn;
    hubVersion: string;
    active_only?: boolean;
    include_defaults?: boolean;
    include_flagged?: boolean;
    kind?: string;
    detectPoisonFn?: PoisonFn;
    now?: number;
  },
) {
  const now = opts.now ?? Date.now();
  const kind = (opts.kind ?? "").trim().toLowerCase();
  if (kind && !MEMORY_KINDS.has(kind)) {
    return { ok: false as const, status: 400, error: "invalid_kind" };
  }
  let redactedCount = 0;
  let skippedCount = 0;
  const exported: Array<Record<string, unknown>> = [];
  for (const m of memories) {
    const expired = typeof m.expires_at === "number" && m.expires_at <= now;
    if (opts.active_only !== false && (!m.active || expired)) continue;
    if (!opts.include_defaults && isDefaultSharedMemory(m)) continue;
    if (kind && m.kind !== kind) continue;
    if (scanFields(m, opts.detectSecretOrPii)) {
      redactedCount++;
      skippedCount++;
      continue;
    }
    const evidence = m.evidence ?? "";
    if (!opts.include_flagged && opts.detectPoisonFn?.({ title: m.title, rule: m.rule, evidence })) {
      skippedCount++;
      continue;
    }
    exported.push({
      export_key: computeMemoryExportKey(m),
      title: m.title,
      rule: m.rule,
      scope: m.scope,
      kind: m.kind ?? "rule",
      tags: m.tags,
      coupled_tags: m.coupled_tags ?? [],
      evidence,
      source_bot: m.source_bot,
      active: m.active,
      expires_at: m.expires_at ?? null,
      was_verified: m.verified === true,
    });
  }
  return {
    ok: true as const,
    schema_version: MEMORY_BUNDLE_SCHEMA_VERSION,
    exported_at: new Date(now).toISOString(),
    hub_version: opts.hubVersion,
    /** Rows withheld because of a secret/PII finding (subset of skipped_count). */
    redacted_count: redactedCount,
    skipped_count: skippedCount,
    memories: exported,
  };
}

/** Trimmed bounded string; `null` when the type or length is wrong. Never truncates. */
function boundedString(raw: unknown, min: number, max: number, fallback = ""): string | null {
  if (raw === undefined || raw === null) raw = fallback;
  if (typeof raw !== "string") return null;
  const value = raw.trim();
  return value.length >= min && value.length <= max ? value : null;
}

function boundedTags(raw: unknown): string[] | null {
  if (raw === undefined || raw === null) return [];
  if (!Array.isArray(raw) || raw.length > 12) return null;
  const tags = raw.map((tag) => boundedString(tag, 0, 64));
  return tags.every((tag) => tag !== null) ? (tags as string[]).filter(Boolean) : null;
}

/** Allowlisted `SharedMemoryInput` for one bundle item, or a generic reason code. */
function parseItem(raw: unknown, detect: ScanFn): SharedMemoryInput | string {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return "invalid_item";
  const item = raw as Record<string, unknown>;
  const title = boundedString(item.title, 1, 120);
  if (title === null) return "invalid_title";
  const rule = boundedString(item.rule, 1, 1000);
  if (rule === null) return "invalid_rule";
  const scope = boundedString(item.scope, 0, 60);
  if (scope === null) return "invalid_scope";
  const kind = typeof item.kind === "string" ? item.kind.trim().toLowerCase() : "";
  if (!MEMORY_KINDS.has(kind)) return "invalid_kind";
  const tags = boundedTags(item.tags);
  if (tags === null) return "invalid_tags";
  const coupledTags = boundedTags(item.coupled_tags);
  if (coupledTags === null) return "invalid_coupled_tags";
  const evidence = boundedString(item.evidence, 0, 2000);
  if (evidence === null) return "invalid_evidence";
  const sourceBot = boundedString(item.source_bot, 0, 120);
  if (sourceBot === null) return "invalid_source_bot";
  if (item.active !== undefined && typeof item.active !== "boolean") return "invalid_active";
  const expiresAt = item.expires_at ?? null;
  if (expiresAt !== null && !(typeof expiresAt === "number" && Number.isFinite(expiresAt) && expiresAt > 0)) {
    return "invalid_expires_at";
  }
  // Built-in guidelines are seeded per hub; a bundle may not impersonate them.
  if (
    sourceBot.toLowerCase() === "hubbot-default"
    || [...tags, ...coupledTags].some((tag) => tag.toLowerCase().startsWith("default:"))
  ) {
    return "reserved_default";
  }
  const input: SharedMemoryInput = {
    title,
    rule,
    scope: scope || "global",
    kind: kind as HubBotMemoryKind,
    tags,
    coupled_tags: coupledTags,
    evidence,
    source_bot: sourceBot,
    active: item.active !== false,
    expires_at: expiresAt as number | null,
    verified: false,
  };
  return scanFields({ ...input, title, rule, scope, tags }, detect) ?? input;
}

export function validateMemoryImportBundle(
  rawText: string,
  existingMemories: SharedMemoryCard[],
  opts: { detectSecretOrPii: ScanFn; detectPoisonFn?: PoisonFn; now?: number },
) {
  const fail = (status: number, error: string) => ({ ok: false as const, status, error });
  if (Buffer.byteLength(rawText, "utf8") > MEMORY_BUNDLE_MAX_BYTES) return fail(413, "payload_too_large");
  let bundle: Record<string, unknown>;
  try {
    bundle = JSON.parse(rawText);
  } catch {
    return fail(400, "invalid_json");
  }
  if (!bundle || typeof bundle !== "object" || Array.isArray(bundle)) return fail(400, "invalid_bundle");
  if (bundle.schema_version !== MEMORY_BUNDLE_SCHEMA_VERSION) return fail(400, "unsupported_schema_version");
  // A mistyped flag (e.g. "true") must not silently turn a preview into a write.
  if (bundle.dry_run !== undefined && typeof bundle.dry_run !== "boolean") return fail(400, "invalid_dry_run");
  const items = bundle.memories;
  if (!Array.isArray(items) || items.length === 0) return fail(400, "memories_required");
  if (items.length > MEMORY_BUNDLE_MAX_ITEMS) return fail(400, "too_many_memories");

  const now = opts.now ?? Date.now();
  const seen = new Set(existingMemories.map(memoryIdentity));
  const accepted: SharedMemoryInput[] = [];
  const rejected: Array<{ index: number; reason: string }> = [];
  let skippedDuplicates = 0;
  let skippedExpired = 0;
  let flaggedPoisonCount = 0;
  items.forEach((raw, index) => {
    const input = parseItem(raw, opts.detectSecretOrPii);
    if (typeof input === "string") {
      rejected.push({ index, reason: input });
      return;
    }
    if (typeof input.expires_at === "number" && input.expires_at <= now) {
      skippedExpired++;
      return;
    }
    const identity = memoryIdentity(input);
    if (seen.has(identity)) {
      skippedDuplicates++;
      return;
    }
    seen.add(identity);
    if (opts.detectPoisonFn?.({ title: input.title, rule: input.rule, evidence: input.evidence ?? "" })) {
      flaggedPoisonCount++;
    }
    accepted.push(input);
  });
  return {
    ok: true as const,
    dry_run: bundle.dry_run === true,
    accepted,
    rejected,
    skipped_duplicates: skippedDuplicates,
    skipped_expired: skippedExpired,
    flagged_poison_count: flaggedPoisonCount,
  };
}
