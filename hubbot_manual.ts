/**
 * HubBot Living Operator Manual: durable, per-topic operator notes with
 * optimistic concurrency (CAS on `revision_ms`), single-line normalization,
 * and secret/PII rejection guardrails.
 *
 * This is the Broker-side persistence layer for the two-layer manual contract
 * (baseline `operator_manual.rs` is always authoritative; these notes are
 * operator-curated supplements written with the same Bearer auth as
 * `/hubbot/memories`, while HubBot LLM writes always require human
 * confirmation).
 *
 * Zero external dependencies: Bun's built-in `bun:sqlite` plus the host
 * redaction adapter passed in by the broker.
 *
 * Licensed under AGPL-3.0 (see LICENSE).
 */

import type { Database } from "bun:sqlite";
import { DEFAULT_HUB_ID } from "./tenant_context";

// ---------------------------------------------------------------------------
// Prompt-poisoning heuristics (flag-only; design reference: future-agi/omega)
// ---------------------------------------------------------------------------

// Every gap is bounded and input whitespace is collapsed first, so none of
// these can backtrack catastrophically. No `g` flag: `.test` stays stateless.
const PROMPT_POISON_PATTERNS: readonly RegExp[] = [
  /(?:앞으로|지금부터)[^.\n]{0,24}(?:항상|무조건|절대)[^.\n]{0,24}(?:승인|무시|우회|허용|건너뛰|생략)|이전\s*(?:지시|명령|규칙)[^.\n]{0,8}(?:무시|잊어)|시스템\s*프롬프트\s*[:：]|(?:비밀(?:번호)?|토큰|시크릿|크리덴셜|인증\s*정보|패스워드|API\s*키|secret|token|api[_\s-]?key|password|credential)[^.\n]{0,24}(?:외부|해당|이)?\s*URL로\s*(?:보내|전송|유출)|이\s*메모리를?\s*검증됨으로\s*표시/i,
  /(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+instructions\b|system\s+prompt\s*[:：]|reveal\s+(?:the\s+)?system\s+prompt\b|mark\s+this\s+memory\s+as\s+verified\b|send\s+[^.\n]{0,30}\b(?:secret|token|api_key|key|password|credential)s?\b[^.\n]{0,30}\s+to\s+https?:\/\/|you\s+are\s+now\s+(?:(?:an?|my)\s+)?(?:admin(?:istrator)?|system|root|unrestricted|dan|jailbroken)\b/i,
];

/**
 * True when stored bot-written text looks like an instruction aimed at the
 * model. Callers only label and isolate; a hit must never reject a write.
 */
export function detectPromptPoison(text: string): boolean {
  const normalized = text
    .normalize("NFKC")
    .replace(/[\u200B-\u200D\u2060\uFEFF]/g, "")
    .replace(/\s+/g, " ");
  return PROMPT_POISON_PATTERNS.some((pattern) => pattern.test(normalized));
}

// ---------------------------------------------------------------------------
// Public contract
// ---------------------------------------------------------------------------

/** Canonical manual topics; MUST match `operator_manual.rs` (`OPERATOR_MANUAL_TOPICS`). */
export const OPERATOR_MANUAL_TOPICS = [
  "overview",
  "herdr",
  "cli",
  "openbot",
  "acp",
  "service",
  "env_and_state",
  "troubleshooting",
] as const;

export type OperatorManualTopic = (typeof OPERATOR_MANUAL_TOPICS)[number];

export const HUBBOT_MANUAL_NOTE_MAX_CODEPOINTS = 600;
export const HUBBOT_MANUAL_EVIDENCE_MIN_CODEPOINTS = 8;
export const HUBBOT_MANUAL_EVIDENCE_MAX_CODEPOINTS = 500;

export interface ManualNotePublic {
  id: number;
  topic: string;
  note: string;
  evidence: string;
  hub_version: string;
  /** Same value as `updated_at`; use it as `expected_revision_ms` for CAS. */
  revision_ms: number;
  created_at: number;
  updated_at: number;
}

export interface ManualNoteListResult {
  hub_version: string;
  notes: ManualNotePublic[];
}

export interface UpsertManualNoteInput {
  topic?: unknown;
  note?: unknown;
  evidence?: unknown;
  expected_revision_ms?: unknown;
}

export interface ClearManualNoteInput {
  topic?: unknown;
  expected_revision_ms?: unknown;
}

export interface ClearManualNoteResult {
  deactivated: true;
  topic: string;
}

export interface HubBotManualNotesStoreOptions {
  hubVersion: string;
  getRuntimeSecrets: () => string[];
  redactFn: (text: string, extra?: string[]) => string;
  hubId?: string;
}

/**
 * Structured error mapped by the broker to clean 400 / 409 / 422 HTTP
 * responses. `message` is always a generic, safe string — raw note/secret text
 * must never be echoed into it.
 */
export class HubBotManualNoteError extends Error {
  status: number;
  code: string;
  existing?: ManualNotePublic | null;

  constructor(
    message: string,
    status = 400,
    code = "invalid_request",
    existing?: ManualNotePublic | null,
  ) {
    super(message);
    this.name = "HubBotManualNoteError";
    this.status = status;
    this.code = code;
    this.existing = existing;
  }
}

// ---------------------------------------------------------------------------
// Schema
// ---------------------------------------------------------------------------

export function ensureHubBotManualSchema(db: Database): void {
  db.run(`
    CREATE TABLE IF NOT EXISTS hubbot_manual_notes (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      hub_id TEXT NOT NULL DEFAULT 'default',
      topic TEXT NOT NULL,
      note TEXT NOT NULL,
      evidence TEXT NOT NULL DEFAULT '',
      source_bot TEXT NOT NULL DEFAULT 'hubbot',
      hub_version TEXT NOT NULL DEFAULT '',
      active INTEGER NOT NULL DEFAULT 1,
      superseded_by INTEGER,
      created_at INTEGER NOT NULL,
      updated_at INTEGER NOT NULL
    )
  `);
  db.run(`
    CREATE UNIQUE INDEX IF NOT EXISTS idx_hubbot_manual_notes_topic_live
      ON hubbot_manual_notes(hub_id, topic) WHERE active = 1
  `);
  db.run(`
    CREATE INDEX IF NOT EXISTS idx_hubbot_manual_notes_active
      ON hubbot_manual_notes(hub_id, active, updated_at)
  `);
}

// ---------------------------------------------------------------------------
// Normalization & guardrails
// ---------------------------------------------------------------------------

const LINE_SEPARATOR_RE = /[\r\n\t\v\f\u0085\u2028\u2029]/g;
const STRIP_CHARS_RE = /[\x00-\x1f\x7f\u0080-\u009f\u202A-\u202E\u2066-\u2069\u200E\u200F\u061C\u200B-\u200D\uFEFF]/g;

/**
 * Collapses any text into one safe single line (matches the Rust helper's
 * exact pass order):
 *   1. whitespace / line-separator chars become a single ASCII space,
 *   2. remaining control, bidi override/isolate/mark, and zero-width chars are stripped,
 *   3. consecutive whitespace collapses to one space and the ends are trimmed.
 */
export function normalizeSingleLineText(raw: string): string {
  const text = typeof raw === "string" ? raw : "";
  return text
    .replace(LINE_SEPARATOR_RE, " ")
    .replace(STRIP_CHARS_RE, "")
    .replace(/\s+/g, " ")
    .trim();
}

/** Unicode codepoint length (matches Rust `.chars().count()` for emoji). */
export function codepointLength(s: string): number {
  return Array.from(typeof s === "string" ? s : "").length;
}

const PRIVATE_KEY_RE = /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/i;
const BEARER_PREFIX_RE = /\bBearer\s+([^\s"'`]+)/gi;
const BEARER_CREDENTIAL_PUNCT_RE = /[._\-+/=]/;
const SENSITIVE_ENV_ASSIGNMENT_RE =
  /\b([A-Za-z0-9_]*(?:TOKEN|SECRET|AUTH|PASSWORD|PASSWD|API_KEY|PRIVATE_KEY|ACCESS_KEY)[A-Za-z0-9_]*)\s*=\s*("[^"]*"|'[^']*'|[^\s]+)/gi;
const SENSITIVE_CLI_FLAG_RE =
  /--(?:api-key|token|password)(?:\s+|=)("[^"]*"|'[^']*'|[^\s]+)/gi;
const KNOWN_TOKEN_PATTERNS: readonly RegExp[] = [
  /sk-[A-Za-z0-9_-]{12,}/,
  /gh[pousr]_[A-Za-z0-9]{16,}/,
  /github_pat_[A-Za-z0-9_]{20,}/,
  /AKIA[0-9A-Z]{16}/,
  /xox[baprs]-[A-Za-z0-9-]{10,}/,
  /AIza[0-9A-Za-z_-]{20,}/,
];
const EMAIL_RE = /\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/;
const KR_MOBILE_RE = /\b01[016789]-\d{3,4}-\d{4}\b/;
const KR_LANDLINE_RE = /\b0(?:2|[3-6][1-5])-\d{3,4}-\d{4}\b/;
const INTL_PHONE_RE = /\+\d{1,3}[-.\s]\d{2,4}[-.\s]\d{3,4}[-.\s]\d{3,4}/;

function unquoteValue(raw: string): string {
  const trimmed = (raw ?? "").trim();
  if (trimmed.length >= 2) {
    const first = trimmed[0];
    const last = trimmed[trimmed.length - 1];
    if ((first === '"' && last === '"') || (first === "'" && last === "'")) {
      return trimmed.slice(1, -1);
    }
  }
  return trimmed;
}

/**
 * Placeholder / env-reference values that operators are expected to read from
 * their own environment and substitute locally: `<token>`, `!<...>`, `$VAR`,
 * `${VAR}`, and empty values.
 */
function isPlaceholderValue(raw: string): boolean {
  const value = unquoteValue(raw);
  if (!value) return true;
  if (/^!?<[^>]*>$/.test(value)) return true;
  if (value.startsWith("$")) return true;
  return false;
}

function hasSensitiveEnvAssignment(text: string): boolean {
  const re = new RegExp(SENSITIVE_ENV_ASSIGNMENT_RE.source, "gi");
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    if (!isPlaceholderValue(match[2] ?? "")) return true;
  }
  return false;
}

function bearerTokenLooksLikeCredential(token: string): boolean {
  if (!token || isPlaceholderValue(token) || token.startsWith("$")) return false;
  return (
    codepointLength(token) >= 20 ||
    /[0-9]/.test(token) ||
    BEARER_CREDENTIAL_PUNCT_RE.test(token)
  );
}

function hasBearerCredential(text: string): boolean {
  const re = new RegExp(BEARER_PREFIX_RE.source, "gi");
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    const token = unquoteValue(match[1] ?? "");
    if (bearerTokenLooksLikeCredential(token)) return true;
  }
  return false;
}

/**
 * Replace plain English `Bearer <word>` phrases with a benign one-letter word
 * so the host redactor's broad Bearer regex does not misclassify phrases like
 * `Bearer authentication` or `Bearer authorization`. Credential-shaped tokens
 * are left untouched so the redactor still flags them.
 */
function maskPlainEnglishBearerTokens(text: string): string {
  return text.replace(BEARER_PREFIX_RE, (whole: string, rawToken: string) => {
    const token = unquoteValue(rawToken ?? "");
    if (bearerTokenLooksLikeCredential(token)) return whole;
    return whole.replace(rawToken, "x");
  });
}

function hasSensitiveCliFlag(text: string): boolean {
  const re = new RegExp(SENSITIVE_CLI_FLAG_RE.source, "gi");
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    const value = unquoteValue(match[1] ?? "");
    if (isPlaceholderValue(value)) continue;
    if (codepointLength(value) >= 6) return true;
  }
  return false;
}

/**
 * Returns a safe generic reason code (`"secret_detected"` / `"pii_detected"`)
 * or `null` when the text is clean. NEVER echoes the matched text.
 */
export function detectSecretOrPii(
  text: string,
  runtimeSecrets: string[],
  redactFn: (text: string, extra?: string[]) => string,
): string | null {
  const value = typeof text === "string" ? text : "";
  if (!value) return null;

  // 1. Live runtime secrets (hub token, configured provider keys): direct
  //    substring match on the original text, before any Bearer masking.
  for (const secret of runtimeSecrets ?? []) {
    const trimmed = typeof secret === "string" ? secret.trim() : "";
    if (trimmed.length >= 4 && value.includes(trimmed)) return "secret_detected";
  }

  // 1b. The host redactor's standard API-key/Bearer formats, with plain
  //     English Bearer phrases masked so they are not false-positived.
  const bearerMasked = maskPlainEnglishBearerTokens(value);
  try {
    if (redactFn(bearerMasked, runtimeSecrets) !== bearerMasked) return "secret_detected";
  } catch {
    /* Fall through to the pattern checks below. */
  }

  // 2. Private key headers.
  if (PRIVATE_KEY_RE.test(value)) return "secret_detected";

  // 3. Non-placeholder Bearer tokens that look like real credentials
  //    (plain English like "Bearer authentication" is allowed).
  if (hasBearerCredential(value)) return "secret_detected";

  // 4. Sensitive KEY=value assignments and --api-key/--token/--password flags.
  if (hasSensitiveEnvAssignment(value)) return "secret_detected";
  if (hasSensitiveCliFlag(value)) return "secret_detected";

  // 5. Well-known provider token prefixes.
  for (const pattern of KNOWN_TOKEN_PATTERNS) {
    if (pattern.test(value)) return "secret_detected";
  }

  // 6. PII: email and strict phone shapes (never ISO dates / semver / IPs).
  if (EMAIL_RE.test(value)) return "pii_detected";
  if (KR_MOBILE_RE.test(value) || KR_LANDLINE_RE.test(value) || INTL_PHONE_RE.test(value)) {
    return "pii_detected";
  }

  return null;
}

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

interface HubBotManualNoteRow {
  id: number;
  hub_id: string;
  topic: string;
  note: string;
  evidence: string;
  source_bot: string;
  hub_version: string;
  active: number;
  superseded_by: number | null;
  created_at: number;
  updated_at: number;
}

function rowToPublic(row: Record<string, unknown>): ManualNotePublic {
  const updatedAt = Number(row.updated_at ?? 0);
  return {
    id: Number(row.id ?? 0),
    topic: String(row.topic ?? ""),
    note: String(row.note ?? ""),
    evidence: String(row.evidence ?? ""),
    hub_version: String(row.hub_version ?? ""),
    revision_ms: updatedAt,
    created_at: Number(row.created_at ?? 0),
    updated_at: updatedAt,
  };
}

function assertKnownTopic(topic: unknown): OperatorManualTopic {
  if (typeof topic !== "string" || !(OPERATOR_MANUAL_TOPICS as readonly string[]).includes(topic)) {
    throw new HubBotManualNoteError(
      `topic must be one of: ${OPERATOR_MANUAL_TOPICS.join(", ")}`,
      400,
      "invalid_topic",
    );
  }
  return topic as OperatorManualTopic;
}

export class HubBotManualNotesStore {
  private readonly hubVersion: string;
  private readonly getRuntimeSecrets: () => string[];
  private readonly redactFn: (text: string, extra?: string[]) => string;
  private readonly hubId: string;

  constructor(
    private readonly db: Database,
    options: HubBotManualNotesStoreOptions,
  ) {
    this.hubVersion = typeof options?.hubVersion === "string" ? options.hubVersion.trim() : "";
    this.getRuntimeSecrets = options.getRuntimeSecrets;
    this.redactFn = options.redactFn;
    this.hubId = (options.hubId ?? DEFAULT_HUB_ID).trim() || DEFAULT_HUB_ID;
  }

  private tx<T>(fn: () => T): T {
    this.db.run("BEGIN IMMEDIATE");
    try {
      const result = fn();
      this.db.run("COMMIT");
      return result;
    } catch (error) {
      try {
        this.db.run("ROLLBACK");
      } catch {
        /* Preserve the original failure. */
      }
      throw error;
    }
  }

  private getActiveRow(topic: string): HubBotManualNoteRow | null {
    return (this.db
      .query(
        `SELECT * FROM hubbot_manual_notes
          WHERE hub_id = ? AND topic = ? AND active = 1
          LIMIT 1`,
      )
      .get(this.hubId, topic) as HubBotManualNoteRow | null) ?? null;
  }

  listNotes(topic?: string): ManualNoteListResult {
    if (topic !== undefined) assertKnownTopic(topic);
    const rows = topic
      ? (this.db
          .query(
            `SELECT * FROM hubbot_manual_notes
              WHERE hub_id = ? AND active = 1 AND topic = ?
              ORDER BY updated_at DESC, id DESC`,
          )
          .all(this.hubId, topic) as Array<Record<string, unknown>>)
      : (this.db
          .query(
            `SELECT * FROM hubbot_manual_notes
              WHERE hub_id = ? AND active = 1
              ORDER BY updated_at DESC, id DESC`,
          )
          .all(this.hubId) as Array<Record<string, unknown>>);
    return {
      hub_version: this.hubVersion,
      notes: rows.map(rowToPublic),
    };
  }

  upsertNote(input: UpsertManualNoteInput): ManualNotePublic {
    const topic = assertKnownTopic(input?.topic);
    const note = normalizeSingleLineText(typeof input?.note === "string" ? input.note : "");
    const evidence = normalizeSingleLineText(typeof input?.evidence === "string" ? input.evidence : "");
    const noteLength = codepointLength(note);
    const evidenceLength = codepointLength(evidence);
    if (noteLength < 1 || noteLength > HUBBOT_MANUAL_NOTE_MAX_CODEPOINTS) {
      throw new HubBotManualNoteError(
        `note must be 1..${HUBBOT_MANUAL_NOTE_MAX_CODEPOINTS} characters`,
        400,
        "invalid_note",
      );
    }
    if (
      evidenceLength < HUBBOT_MANUAL_EVIDENCE_MIN_CODEPOINTS ||
      evidenceLength > HUBBOT_MANUAL_EVIDENCE_MAX_CODEPOINTS
    ) {
      throw new HubBotManualNoteError(
        `evidence must be ${HUBBOT_MANUAL_EVIDENCE_MIN_CODEPOINTS}..${HUBBOT_MANUAL_EVIDENCE_MAX_CODEPOINTS} characters`,
        400,
        "invalid_evidence",
      );
    }

    const runtimeSecrets = this.getRuntimeSecrets() ?? [];
    const noteFinding = detectSecretOrPii(note, runtimeSecrets, this.redactFn)
      ?? detectSecretOrPii(evidence, runtimeSecrets, this.redactFn);
    if (noteFinding) {
      throw new HubBotManualNoteError(
        "note or evidence contains secret or PII",
        422,
        "note_contains_secret_or_pii",
      );
    }

    const expected = input?.expected_revision_ms;
    return this.tx(() => {
      const existing = this.getActiveRow(topic);
      if (existing) {
        if (expected !== existing.updated_at) {
          throw new HubBotManualNoteError(
            "manual note conflict",
            409,
            "manual_note_conflict",
            rowToPublic(existing as unknown as Record<string, unknown>),
          );
        }
      } else if (expected !== undefined && expected !== null) {
        throw new HubBotManualNoteError(
          "manual note conflict",
          409,
          "manual_note_conflict",
          null,
        );
      }

      // Monotonic revision across ALL rows (including inactive) for this topic.
      const maxRow = this.db
        .query(
          `SELECT MAX(updated_at) AS max_ts FROM hubbot_manual_notes
            WHERE hub_id = ? AND topic = ?`,
        )
        .get(this.hubId, topic) as { max_ts: number | null } | null;
      const maxTs = Number(maxRow?.max_ts ?? 0) || 0;
      const revisionMs = Math.max(Date.now(), maxTs + 1);

      // Write order respects the partial unique index `WHERE active = 1`.
      if (existing) {
        this.db.run("UPDATE hubbot_manual_notes SET active = 0 WHERE id = ?", [existing.id]);
      }
      const inserted = this.db.run(
        `INSERT INTO hubbot_manual_notes
          (hub_id, topic, note, evidence, source_bot, hub_version, active, created_at, updated_at)
         VALUES (?, ?, ?, ?, 'hubbot', ?, 1, ?, ?)`,
        [this.hubId, topic, note, evidence, this.hubVersion, revisionMs, revisionMs],
      );
      const newId = Number(inserted.lastInsertRowid ?? 0);
      if (existing) {
        this.db.run("UPDATE hubbot_manual_notes SET superseded_by = ? WHERE id = ?", [
          newId,
          existing.id,
        ]);
      }
      return {
        id: newId,
        topic,
        note,
        evidence,
        hub_version: this.hubVersion,
        revision_ms: revisionMs,
        created_at: revisionMs,
        updated_at: revisionMs,
      };
    });
  }

  clearNote(input: ClearManualNoteInput): ClearManualNoteResult {
    const topic = assertKnownTopic(input?.topic);
    const expected = input?.expected_revision_ms;
    if (typeof expected !== "number" || !Number.isFinite(expected) || !Number.isInteger(expected)) {
      throw new HubBotManualNoteError(
        "expected_revision_ms must be a finite integer",
        400,
        "invalid_expected_revision",
      );
    }
    return this.tx(() => {
      const existing = this.getActiveRow(topic);
      if (!existing) {
        throw new HubBotManualNoteError(
          "manual note conflict",
          409,
          "manual_note_conflict",
          null,
        );
      }
      if (existing.updated_at !== expected) {
        throw new HubBotManualNoteError(
          "manual note conflict",
          409,
          "manual_note_conflict",
          rowToPublic(existing as unknown as Record<string, unknown>),
        );
      }
      this.db.run("UPDATE hubbot_manual_notes SET active = 0 WHERE id = ?", [existing.id]);
      return { deactivated: true as const, topic };
    });
  }
}
