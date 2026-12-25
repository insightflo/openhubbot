// Pure 4-tier notification policy and incident marker parser.
// Shared across broker.remote-hub.ts and broker/telephony.ts.
// No DB or I/O imports so every decision rule is deterministic and testable.

export const NOTIFY_MODES = ["all", "focus", "decisions", "off"] as const;
export type NotifyMode = (typeof NOTIFY_MODES)[number];

export const DEFAULT_NOTIFY_MODE: NotifyMode = "all";
export const DEFAULT_OUTAGE_OFFLINE_THRESHOLD_MS = 15 * 60 * 1000;
/** An open incident nobody re-reported for this long rings again on the next report. */
export const INCIDENT_REALERT_AFTER_MS = 6 * 60 * 60 * 1000;
export const FOCUS_HUMAN_REPLY_WINDOW_MS = 15 * 60 * 1000;

export type NotifyKind =
  | "approval"
  | "decision"
  | "incident_open"
  | "incident_resolve"
  | "daily_briefing"
  | "task_review"
  | "schedule_escalation"
  | "direct_reply"
  | "message"
  | "proactive";

export interface NotifyContext {
  replyToHuman?: boolean;
  firstBotReplyInHumanWindow?: boolean;
  proactive?: boolean;
  fromKind?: string | null;
  isDailyBriefing?: boolean;
}

export interface IncidentMarker {
  kind: "open" | "resolve";
  target: string;
  targetKey: string;
}

export function isValidNotifyMode(value: unknown): value is NotifyMode {
  return typeof value === "string" && (NOTIFY_MODES as readonly string[]).includes(value.trim().toLowerCase());
}

export function parseNotifyModeStrict(value: unknown): NotifyMode | null {
  if (typeof value !== "string") return null;
  const normalized = value.trim().toLowerCase();
  return (NOTIFY_MODES as readonly string[]).includes(normalized) ? (normalized as NotifyMode) : null;
}

export function normalizeNotifyMode(value: unknown, fallback: NotifyMode = DEFAULT_NOTIFY_MODE): NotifyMode {
  return parseNotifyModeStrict(value) ?? fallback;
}

export function resolveEffectiveNotifyMode(params: {
  notifyMode?: string | null;
  notifyMuted?: boolean | number | null;
  defaultMode?: string | null;
}): NotifyMode {
  const explicit = parseNotifyModeStrict(params.notifyMode);
  if (explicit) return explicit;
  if (params.notifyMuted === true || params.notifyMuted === 1) return "off";
  return normalizeNotifyMode(params.defaultMode, DEFAULT_NOTIFY_MODE);
}

export function getOutageOfflineThresholdMs(envValue: string | undefined = process.env.OUTAGE_OFFLINE_THRESHOLD_MS): number {
  if (!envValue) return DEFAULT_OUTAGE_OFFLINE_THRESHOLD_MS;
  const parsed = Number(envValue.trim());
  if (!Number.isFinite(parsed) || parsed < 0) return DEFAULT_OUTAGE_OFFLINE_THRESHOLD_MS;
  return Math.trunc(parsed);
}

export function shouldOpenOfflineIncident(
  offlineSinceMs: number | null | undefined,
  nowMs: number,
  thresholdMs: number = getOutageOfflineThresholdMs(),
): boolean {
  if (offlineSinceMs === null || offlineSinceMs === undefined || !Number.isFinite(offlineSinceMs)) return false;
  if (!Number.isFinite(nowMs)) return false;
  return nowMs - offlineSinceMs >= Math.max(0, thresholdMs);
}

/**
 * Whether a repeated `[장애]` for an already-open incident must ring again.
 * A lost or differently named `[장애해소]` would otherwise keep the incident
 * open forever and swallow the next real outage of the same target.
 */
export function shouldRealertOpenIncident(
  updatedAt: string | null | undefined,
  nowMs: number,
  windowMs: number = INCIDENT_REALERT_AFTER_MS,
): boolean {
  const lastMs = Date.parse(updatedAt ?? "");
  return !Number.isFinite(lastMs) || nowMs - lastMs >= windowMs;
}

export function normalizeIncidentTargetKey(target: string): string {
  let cleaned = target
    .toLowerCase()
    .trim()
    .replace(/^(?:\[(?:장애해소|장애)\]\s*)+/, "")
    .replace(/^[`"'():;,.\-\s]+|[`"'():;,.\-\s]+$/g, "")
    .replace(/\s+/g, " ")
    .trim();
  while (
    cleaned.length >= 2
    && (
      (cleaned.startsWith("[") && cleaned.endsWith("]"))
      || (cleaned.startsWith("(") && cleaned.endsWith(")"))
      || (cleaned.startsWith("{") && cleaned.endsWith("}"))
    )
  ) {
    cleaned = cleaned.slice(1, -1).replace(/^[`"'():;,.\-\s]+|[`"'():;,.\-\s]+$/g, "").trim();
  }
  return cleaned.slice(0, 120);
}

/**
 * Parses an incident marker strictly on the FIRST non-empty line of a message.
 * Rejects code fences (``` / ~~~), block quotes (>), inline backtick-wrapped
 * tags (`[장애] ...`), and markers buried in prose.
 */
export function parseIncidentMarker(text: string | null | undefined): IncidentMarker | null {
  if (typeof text !== "string" || !text) return null;
  const lines = text.split(/\r?\n/);
  let firstNonEmpty: string | null = null;
  for (const rawLine of lines) {
    if (rawLine.trim().length > 0) {
      firstNonEmpty = rawLine;
      break;
    }
  }
  if (firstNonEmpty === null) return null;
  const trimmed = firstNonEmpty.trim();
  // Reject code fences, block quotes, and inline code spans before/wrapping the marker.
  if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) return null;
  if (trimmed.startsWith(">")) return null;
  if (trimmed.startsWith("`")) return null;

  const match = /^\[(장애해소|장애)\]\s+(\S.*)$/.exec(trimmed);
  if (!match) return null;
  const tag = match[1];
  const rawTarget = match[2].trim().slice(0, 160);
  if (!rawTarget) return null;
  const targetKey = normalizeIncidentTargetKey(rawTarget);
  if (!targetKey) return null;
  return {
    kind: tag === "장애해소" ? "resolve" : "open",
    target: rawTarget,
    targetKey,
  };
}

export function canDispatchNotify(mode: NotifyMode, kind: NotifyKind, ctx: NotifyContext = {}): boolean {
  if (mode === "off") return false;
  if (mode === "all") return true;

  const isDecisionKind =
    kind === "approval"
    || kind === "decision"
    || kind === "incident_open"
    || kind === "incident_resolve"
    || kind === "daily_briefing"
    || ctx.isDailyBriefing === true;

  if (mode === "decisions") return isDecisionKind;

  // mode === "focus"
  if (isDecisionKind) return true;
  // Review waits and unanswered schedules belong in the daily briefing, so
  // only `focus` (and `all`) rings for them.
  if (kind === "task_review" || kind === "schedule_escalation") return true;
  if (kind === "direct_reply") return ctx.proactive !== true && (ctx.fromKind ?? "") !== "system";
  if (kind === "message") {
    if (ctx.proactive === true) return false;
    if ((ctx.fromKind ?? "") === "system") return false;
    return Boolean(ctx.replyToHuman || ctx.firstBotReplyInHumanWindow);
  }
  return false;
}
