/**
 * Standalone minimal-privilege SSRF-pinning HTTP / HTTPS CONNECT / WebSocket
 * egress proxy.
 *
 * ZERO imports of Hub DB, Hub tokens, or Hub admin server — designed to run as
 * an independent minimal-privilege process outside untrusted browser workers
 * (NEVER inside the A1 broker process).
 *
 * Fail-closed with ZERO direct fallback:
 *  - Plain HTTP: optional `allowedMethods` filtering, manual redirect
 *    re-validation, response byte cap, hop-by-hop & credential header stripping,
 *    DNS-pinned TCP dialing.
 *  - HTTPS `CONNECT`: carries opaque encrypted TLS, so this proxy CANNOT inspect
 *    HTTP methods inside `CONNECT` tunnels (never claim GET/HEAD-only for HTTPS
 *    CONNECT). Instead, `CONNECT` enforces:
 *      1) Port 443 only by default (`connectAllowedPorts`),
 *      2) Final pinned IP validation (blocking private/loopback/IMDS/non-2000::/3
 *         IPv6 AND explicit public Hub / internal service host & IP denylist),
 *      3) Proxy auth / anti-open-proxy control (`proxyAuthToken`, stripping
 *         `Proxy-Authorization` and credentials),
 *      4) Hard byte cap (`maxTunnelBytes`), hard duration cap (`maxTunnelDurationMs`),
 *         and concurrent connection cap (`maxConnections`),
 *      5) Fail-closed on any DNS/policy/auth/socket error.
 *  - Zero raw URL path/query audit logging: logs ONLY
 *    `scheme + host + port + path_hash` (first 8 hex chars of SHA-256(pathname))
 *    — NEVER raw pathname, `?query=...`, `#fragment`, cookies, or secrets.
 */

import { createHash, timingSafeEqual } from "node:crypto";
import http from "node:http";
import https from "node:https";
import net from "node:net";
import { lookup as dnsLookup } from "node:dns/promises";

export class EgressPolicyError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "EgressPolicyError";
    this.status = status;
    this.code = code;
  }
}

export interface DnsLookupEntry {
  address: string;
  family: 4 | 6;
}

export type EgressDnsLookupFn = (hostname: string) => Promise<DnsLookupEntry[]>;

export interface ValidatedEgressTarget {
  host: string;
  port: number;
  address: string;
  family: 4 | 6;
}

export interface EgressValidationOptions {
  allowedPorts?: number[];
  allowedHosts?: string[];
  allowedOrigins?: string[];
  blockedHosts?: string[];
  blockedIps?: string[];
  protocol?: "http:" | "https:" | "ws:" | "wss:";
  lookupFn?: EgressDnsLookupFn;
}

export interface EgressAuditEvent {
  ts: string;
  kind: "http" | "connect" | "ws";
  method: string;
  scheme: string;
  host: string;
  port: number;
  path_hash: string;
  resolved_ip: string | null;
  decision: "allow" | "deny";
  reason?: string;
  status?: number;
  duration_ms: number;
  bytes?: number;
}

export function hashEgressPathForLog(pathname: string): string {
  return createHash("sha256").update(pathname || "/").digest("hex").slice(0, 8);
}

export interface WebEgressProxyOptions {
  listenHost?: string;
  listenPort?: number;
  allowedPorts?: number[];
  /** Ports allowed for HTTPS `CONNECT` tunneling (defaults strictly to `[443]`). */
  connectAllowedPorts?: number[];
  allowedHosts?: string[];
  allowedOrigins?: string[];
  /** Optional method allowlist for plain HTTP only (cannot inspect inside TLS CONNECT). */
  allowedMethods?: string[];
  blockedHosts?: string[];
  blockedIps?: string[];
  /** Optional proxy authentication token (prevents open-proxy abuse; constant-time verified). */
  proxyAuthToken?: string;
  maxResponseBytes?: number;
  maxTunnelBytes?: number;
  maxTunnelDurationMs?: number;
  maxConnections?: number;
  maxRedirects?: number;
  followRedirects?: boolean;
  requestTimeoutMs?: number;
  /** Maximum time allowed to receive a complete HTTP request header block (Slowloris defense). */
  headerTimeoutMs?: number;
  /** Maximum byte length of the raw HTTP request-line + headers block (default 16 KiB). */
  maxHeaderBytes?: number;
  /** Maximum number of HTTP request header lines (default 64). */
  maxHeaders?: number;
  lookupFn?: EgressDnsLookupFn;
  /**
   * Optional test-only dial override invoked strictly AFTER the production IP
   * blocklist and DNS validation have succeeded. Never weakens production IP checks.
   */
  connectOverrideFn?: (target: ValidatedEgressTarget) => { host: string; port: number } | null;
  onAudit?: (event: EgressAuditEvent) => void;
}

export interface WebEgressProxyHandle {
  server: net.Server;
  host: string;
  port: number;
  url: string;
  close: () => Promise<void>;
}

export const DEFAULT_MAX_REQUEST_HEADER_BYTES = 16 * 1024; // 16 KiB
export const DEFAULT_MAX_REQUEST_HEADERS = 64;
export const DEFAULT_HEADER_TIMEOUT_MS = 5_000;

export const DEFAULT_ALLOWED_PORTS = Object.freeze([80, 443]);
export const DEFAULT_CONNECT_ALLOWED_PORTS = Object.freeze([443]);
export const WEB_EGRESS_PROXY_MARKER = "openhubbot-web-egress-proxy";
export const DEFAULT_MAX_RESPONSE_BYTES = 2 * 1024 * 1024; // 2 MiB
export const DEFAULT_MAX_TUNNEL_BYTES = 4 * 1024 * 1024; // 4 MiB
export const DEFAULT_REQUEST_TIMEOUT_MS = 15_000;
export const DEFAULT_MAX_TUNNEL_DURATION_MS = 25_000;
export const DEFAULT_MAX_CONNECTIONS = 32;
export const DEFAULT_MAX_REDIRECTS = 5;

const STRIPPED_HEADERS = new Set([
  "proxy-authorization",
  "proxy-authenticate",
  "proxy-connection",
  "connection",
  "keep-alive",
  "te",
  "trailer",
  "transfer-encoding",
  "forwarded",
  "x-forwarded-for",
  "x-forwarded-host",
  "x-forwarded-proto",
  "x-real-ip",
  "x-hub-token",
  "x-vault-bot-key",
  "x-peers-id",
  "x-peers-auth",
]);

function parseStrictIpv4Octets(ip: string): [number, number, number, number] | null {
  const match = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(ip);
  if (!match) return null;
  const parts = [match[1], match[2], match[3], match[4]];
  // Reject leading-zero octal ambiguity like 0177.0.0.1.
  if (parts.some((p) => p.length > 1 && p.startsWith("0"))) return null;
  const octets = parts.map((p) => Number(p)) as [number, number, number, number];
  if (octets.some((n) => !Number.isInteger(n) || n < 0 || n > 255)) return null;
  return octets;
}

/** Self-contained IPv6 parser (8 x 16-bit words, supports `::` and trailing IPv4). */
function parseIpv6WordsLocal(raw: string): number[] | null {
  let ip = String(raw ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!ip) return null;
  const zoneIndex = ip.indexOf("%");
  if (zoneIndex >= 0) ip = ip.slice(0, zoneIndex);
  if (!ip.includes(":")) return null;
  const doubleColonCount = ip.split("::").length - 1;
  if (doubleColonCount > 1) return null;
  const parts = ip.split("::");
  const head = parts[0] ? parts[0].split(":") : [];
  const tail = parts.length === 2 && parts[1] ? parts[1].split(":") : [];

  const expandLastIpv4 = (tokens: string[]): string[] | null => {
    if (!tokens.length) return tokens;
    const last = tokens[tokens.length - 1];
    if (!last.includes(".")) return tokens;
    const octets = parseStrictIpv4Octets(last);
    if (!octets) return null;
    const hi = ((octets[0] << 8) | octets[1]).toString(16);
    const lo = ((octets[2] << 8) | octets[3]).toString(16);
    return [...tokens.slice(0, -1), hi, lo];
  };

  let headTokens: string[];
  let tailTokens: string[];
  if (parts.length === 2) {
    const expandedTail = expandLastIpv4(tail);
    if (!expandedTail) return null;
    headTokens = head;
    tailTokens = expandedTail;
  } else {
    const expandedHead = expandLastIpv4(head);
    if (!expandedHead) return null;
    headTokens = expandedHead;
    tailTokens = [];
  }

  const parseWord = (token: string): number | null => {
    if (!/^[0-9a-f]{1,4}$/.test(token)) return null;
    return parseInt(token, 16);
  };
  const headWords: number[] = [];
  for (const token of headTokens) {
    const word = parseWord(token);
    if (word === null) return null;
    headWords.push(word);
  }
  const tailWords: number[] = [];
  for (const token of tailTokens) {
    const word = parseWord(token);
    if (word === null) return null;
    tailWords.push(word);
  }

  if (parts.length === 1) {
    return headWords.length === 8 ? headWords : null;
  }
  if (headWords.length + tailWords.length > 7) return null;
  const missing = 8 - headWords.length - tailWords.length;
  return [...headWords, ...new Array<number>(missing).fill(0), ...tailWords];
}

function isBlockedIpv4Octets(octets: [number, number, number, number]): boolean {
  const [a, b, c, d] = octets;
  if (a === 0) return true; // 0.0.0.0/8
  if (a === 10) return true; // 10.0.0.0/8
  if (a === 100 && b >= 64 && b <= 127) return true; // 100.64.0.0/10 (CGNAT / Tailscale / Alibaba IMDS)
  if (a === 127) return true; // 127.0.0.0/8
  if (a === 168 && b === 63 && c === 129 && d === 16) return true; // 168.63.129.16/32 (Azure wire server)
  if (a === 169 && b === 254) return true; // 169.254.0.0/16 (AWS/GCP/OCI IMDS / Link-Local)
  if (a === 172 && b >= 16 && b <= 31) return true; // 172.16.0.0/12
  if (a === 192 && b === 0 && c === 0) return true; // 192.0.0.0/24 (OCI metadata / IETF)
  if (a === 192 && b === 0 && c === 2) return true; // 192.0.2.0/24 (TEST-NET-1)
  if (a === 192 && b === 88 && c === 99) return true; // 192.88.99.0/24 (6to4 relay anycast)
  if (a === 192 && b === 168) return true; // 192.168.0.0/16
  if (a === 198 && (b === 18 || b === 19)) return true; // 198.18.0.0/15 (Benchmarking)
  if (a === 198 && b === 51 && c === 100) return true; // 198.51.100.0/24 (TEST-NET-2)
  if (a === 203 && b === 0 && c === 113) return true; // 203.0.113.0/24 (TEST-NET-3)
  if (a >= 224) return true; // 224.0.0.0/4 multicast + 240.0.0.0/4 reserved/broadcast
  return false;
}

function normalizeIpForComparison(raw: string): string | null {
  const cleaned = String(raw ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!cleaned) return null;
  if (!cleaned.includes(":")) {
    const octets = parseStrictIpv4Octets(cleaned);
    return octets ? octets.join(".") : null;
  }
  const words = parseIpv6WordsLocal(cleaned);
  if (!words) return null;
  if (
    words[0] === 0 &&
    words[1] === 0 &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0xffff
  ) {
    return `${(words[6] >> 8) & 0xff}.${words[6] & 0xff}.${(words[7] >> 8) & 0xff}.${words[7] & 0xff}`;
  }
  return words.map((w) => w.toString(16).padStart(4, "0")).join(":");
}

/**
 * Returns `true` if `ip` belongs to any private, loopback, link-local,
 * metadata, multicast, reserved, non-global IPv6, or caller-blocked IP range.
 * Fails closed on malformed/ambiguous literals.
 */
export function isBlockedEgressIp(ip: string, extraBlockedIps?: Iterable<string>): boolean {
  const lower = String(ip ?? "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!lower) return true;

  if (extraBlockedIps) {
    const normTarget = normalizeIpForComparison(lower);
    if (!normTarget) return true;
    for (const blocked of extraBlockedIps) {
      const normBlocked = normalizeIpForComparison(blocked);
      if (normBlocked && normBlocked === normTarget) return true;
    }
  }

  if (!lower.includes(":")) {
    const octets = parseStrictIpv4Octets(lower);
    if (!octets) return true;
    return isBlockedIpv4Octets(octets);
  }

  const words = parseIpv6WordsLocal(lower);
  if (!words) return true;

  // Unwrap IPv4-mapped IPv6 (`::ffff:a.b.c.d`) -> check IPv4 blocklist.
  if (
    words[0] === 0 &&
    words[1] === 0 &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0xffff
  ) {
    const octets: [number, number, number, number] = [
      (words[6] >> 8) & 0xff,
      words[6] & 0xff,
      (words[7] >> 8) & 0xff,
      words[7] & 0xff,
    ];
    return isBlockedIpv4Octets(octets);
  }

  // Unwrap deprecated IPv4-compatible IPv6 (`::a.b.c.d`) -> always block.
  if (
    words[0] === 0 &&
    words[1] === 0 &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0
  ) {
    return true;
  }

  // Unwrap NAT64 well-known prefix (`64:ff9b::/96`) -> always block.
  if (
    words[0] === 0x0064 &&
    words[1] === 0xff9b &&
    words[2] === 0 &&
    words[3] === 0 &&
    words[4] === 0 &&
    words[5] === 0
  ) {
    return true;
  }

  // Permit ONLY global unicast 2000::/3 (blocks ::, ::1, fc00::/7, fe80::/10, ff00::/8, etc.).
  if ((words[0] & 0xe000) !== 0x2000) return true;

  // Inside 2000::/3, reject special-purpose / tunneling / documentation prefixes:
  if (words[0] === 0x2001 && (words[1] & 0xfe00) === 0x0000) return true; // 2001::/23 (Teredo / IETF)
  if (words[0] === 0x2001 && words[1] === 0x0db8) return true; // 2001:db8::/32 (documentation)
  if (words[0] === 0x2002) return true; // 2002::/16 (6to4)
  if (words[0] === 0x3fff && (words[1] & 0xf000) === 0x0000) return true; // 3fff::/20 (RFC 9637 docs)

  return false;
}

function normalizeHost(rawHost: string): string {
  return String(rawHost ?? "")
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, "")
    .replace(/\.+$/, "");
}

function looksLikeNumericOrIpLiteral(host: string): boolean {
  if (!host) return false;
  if (host.includes(":")) return true;
  if (/^[\d.]+$/.test(host)) return true;
  if (/^(?:0x[0-9a-f]+|0[0-7]+|\d+)$/i.test(host)) return true;
  if (host.split(".").every((part) => /^(?:0x[0-9a-f]+|\d+)$/i.test(part))) return true;
  return false;
}

function hostMatchesRule(host: string, ruleRaw: string): boolean {
  const rule = normalizeHost(ruleRaw);
  if (!rule) return false;
  if (rule.startsWith("*.")) {
    const suffix = rule.slice(1);
    return host.endsWith(suffix) && host.length > suffix.length;
  }
  if (rule.startsWith(".")) {
    return host.endsWith(rule) && host.length > rule.length;
  }
  return host === rule;
}

function buildOriginKey(protocol: string, host: string, port: number): string {
  const normProto = protocol.toLowerCase();
  const isDefaultPort =
    ((normProto === "http:" || normProto === "ws:") && port === 80) ||
    ((normProto === "https:" || normProto === "wss:") && port === 443);
  const formattedHost = host.includes(":") ? `[${host}]` : host;
  return isDefaultPort
    ? `${normProto}//${formattedHost}`
    : `${normProto}//${formattedHost}:${port}`;
}

function normalizeAllowedOrigin(raw: string): { origin: string; host: string; port: number } | null {
  try {
    const parsed = new URL(raw.trim());
    if (
      parsed.protocol !== "http:" &&
      parsed.protocol !== "https:" &&
      parsed.protocol !== "ws:" &&
      parsed.protocol !== "wss:"
    ) {
      return null;
    }
    const host = normalizeHost(parsed.hostname);
    const port = parsed.port
      ? Number(parsed.port)
      : parsed.protocol === "https:" || parsed.protocol === "wss:"
        ? 443
        : 80;
    return { origin: buildOriginKey(parsed.protocol, host, port), host, port };
  } catch {
    return null;
  }
}

async function defaultDnsLookup(hostname: string): Promise<DnsLookupEntry[]> {
  const rows = await dnsLookup(hostname, { all: true }).catch(() => []);
  return rows.map((row) => ({
    address: row.address,
    family: row.family === 6 ? 6 : 4,
  }));
}

function constantTimeTokenMatch(expected: string, candidate: string): boolean {
  const a = Buffer.from(expected, "utf-8");
  const b = Buffer.from(candidate, "utf-8");
  if (a.length !== b.length || a.length === 0) return false;
  return timingSafeEqual(a, b);
}

interface IncomingProxyRequest {
  method: string;
  url: string;
  httpVersion: string;
  headers: http.IncomingHttpHeaders;
}

function verifyProxyAuth(
  req: Pick<IncomingProxyRequest, "headers">,
  requiredToken: string | undefined,
): boolean {
  if (!requiredToken) return true;
  const raw = String(req.headers["proxy-authorization"] ?? "").trim();
  if (!raw) return false;
  if (raw.startsWith("Bearer ")) {
    return constantTimeTokenMatch(requiredToken, raw.slice(7).trim());
  }
  if (raw.startsWith("Basic ")) {
    try {
      const decoded = Buffer.from(raw.slice(6).trim(), "base64").toString("utf-8");
      const colonIdx = decoded.indexOf(":");
      const password = colonIdx >= 0 ? decoded.slice(colonIdx + 1) : decoded;
      return constantTimeTokenMatch(requiredToken, password);
    } catch {
      return false;
    }
  }
  return false;
}

/**
 * Validates hostname, port, origin/host allow/deny lists, resolves DNS, and
 * ensures EVERY resolved address passes `isBlockedEgressIp`. Returns the pinned
 * IP address to dial directly (preventing DNS rebinding).
 */
export async function resolveAndValidateEgressTarget(
  rawHost: string,
  rawPort: number,
  opts: EgressValidationOptions = {},
): Promise<ValidatedEgressTarget> {
  const host = normalizeHost(rawHost);
  if (!host || host.length > 253 || /[\s/\\@?#]/.test(host)) {
    throw new EgressPolicyError(400, "invalid_url", "유효하지 않은 대상 호스트입니다.");
  }

  const port = Math.trunc(Number(rawPort));
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new EgressPolicyError(403, "port_not_allowed", "허용되지 않은 포트입니다.");
  }
  const allowedPorts = opts.allowedPorts && opts.allowedPorts.length > 0
    ? opts.allowedPorts
    : [...DEFAULT_ALLOWED_PORTS];
  if (!allowedPorts.includes(port)) {
    throw new EgressPolicyError(403, "port_not_allowed", "허용되지 않은 포트입니다.");
  }

  if (
    host === "localhost" ||
    host.endsWith(".localhost") ||
    host.endsWith(".local") ||
    host.endsWith(".internal") ||
    host.endsWith(".home.arpa")
  ) {
    throw new EgressPolicyError(403, "private_address_blocked", "내부 또는 로컬 호스트는 차단됩니다.");
  }

  if (opts.blockedHosts && opts.blockedHosts.some((rule) => hostMatchesRule(host, rule))) {
    throw new EgressPolicyError(403, "private_address_blocked", "차단된 대상 호스트입니다.");
  }

  if (opts.allowedHosts && opts.allowedHosts.length > 0) {
    if (!opts.allowedHosts.some((rule) => hostMatchesRule(host, rule))) {
      throw new EgressPolicyError(403, "origin_not_allowed", "허용 목록에 없는 호스트입니다.");
    }
  }

  if (opts.allowedOrigins && opts.allowedOrigins.length > 0) {
    const parsedAllowed = opts.allowedOrigins
      .map(normalizeAllowedOrigin)
      .filter((entry): entry is NonNullable<typeof entry> => entry !== null);
    if (parsedAllowed.length === 0) {
      throw new EgressPolicyError(403, "origin_not_allowed", "허용 오리진 설정이 비어 있습니다.");
    }
    const protocol = opts.protocol;
    const matched = protocol
      ? parsedAllowed.some((entry) => {
          const candidateOrigin = buildOriginKey(protocol, host, port);
          const mappedProto =
            protocol === "ws:" ? "http:" : protocol === "wss:" ? "https:" : protocol;
          const mappedOrigin = buildOriginKey(mappedProto, host, port);
          return entry.origin === candidateOrigin || entry.origin === mappedOrigin;
        })
      : parsedAllowed.some((entry) => entry.host === host && entry.port === port);
    if (!matched) {
      throw new EgressPolicyError(403, "origin_not_allowed", "허용 목록에 없는 오리진입니다.");
    }
  }

  if (looksLikeNumericOrIpLiteral(host)) {
    if (isBlockedEgressIp(host, opts.blockedIps)) {
      throw new EgressPolicyError(403, "private_address_blocked", "비공개 또는 예약된 IP 주소는 차단됩니다.");
    }
    const family: 4 | 6 = host.includes(":") ? 6 : 4;
    return { host, port, address: host, family };
  }

  const lookupFn = opts.lookupFn ?? defaultDnsLookup;
  const entries = await lookupFn(host).catch(() => []);
  if (!entries.length) {
    throw new EgressPolicyError(502, "dns_resolution_failed", "대상 호스트를 해석할 수 없습니다.");
  }
  for (const entry of entries) {
    if (!entry?.address || isBlockedEgressIp(entry.address, opts.blockedIps)) {
      throw new EgressPolicyError(403, "private_address_blocked", "대상이 비공개 또는 차단된 주소로 해석되었습니다.");
    }
  }
  const chosen = entries[0];
  return {
    host,
    port,
    address: chosen.address,
    family: chosen.family === 6 ? 6 : 4,
  };
}

function stripRequestHeaders(
  rawHeaders: http.IncomingHttpHeaders,
  keepUpgrade: boolean,
): Record<string, string | string[]> {
  const connectionTokens = new Set<string>();
  const connVal = rawHeaders["connection"];
  if (typeof connVal === "string") {
    for (const tok of connVal.split(",")) {
      const cleaned = tok.trim().toLowerCase();
      if (cleaned) connectionTokens.add(cleaned);
    }
  }

  const out: Record<string, string | string[]> = {};
  for (const [key, value] of Object.entries(rawHeaders)) {
    if (value === undefined) continue;
    const lower = key.toLowerCase();
    if (keepUpgrade && (lower === "connection" || lower === "upgrade")) {
      out[key] = value;
      continue;
    }
    if (STRIPPED_HEADERS.has(lower)) continue;
    if (lower.startsWith("proxy-")) continue;
    if (connectionTokens.has(lower) && !(keepUpgrade && lower === "upgrade")) continue;
    out[key] = value;
  }
  return out;
}

function parseAuthority(authority: string, defaultPort: number): { host: string; port: number } | null {
  const trimmed = authority.trim();
  if (!trimmed) return null;
  if (trimmed.startsWith("[")) {
    const closeIdx = trimmed.indexOf("]");
    if (closeIdx < 0) return null;
    const host = trimmed.slice(1, closeIdx);
    const rest = trimmed.slice(closeIdx + 1);
    if (!rest) return { host, port: defaultPort };
    if (!rest.startsWith(":")) return null;
    const port = Number(rest.slice(1));
    if (!Number.isInteger(port) || port < 1 || port > 65535) return null;
    return { host, port };
  }
  const lastColon = trimmed.lastIndexOf(":");
  if (lastColon < 0) return { host: trimmed, port: defaultPort };
  const host = trimmed.slice(0, lastColon);
  const port = Number(trimmed.slice(lastColon + 1));
  if (!host || !Number.isInteger(port) || port < 1 || port > 65535) return null;
  return { host, port };
}

function httpStatusText(status: number): string {
  return (
    http.STATUS_CODES[status] ??
    (status === 407
      ? "Proxy Authentication Required"
      : status === 408
        ? "Request Timeout"
        : status === 431
          ? "Request Header Fields Too Large"
          : status === 501
            ? "Not Implemented"
            : status === 403
              ? "Forbidden"
              : status === 400
                ? "Bad Request"
                : status === 503
                  ? "Service Unavailable"
                  : status === 504
                    ? "Gateway Timeout"
                    : "Bad Gateway")
  );
}

function endSocketCleanly(
  socket: net.Socket | import("node:stream").Duplex,
  payload: Buffer | string,
  destroyDelayMs = 200,
): void {
  if (socket.listenerCount("error") === 0) {
    socket.on("error", () => {});
  }
  // Drain any unread trailing bytes so closing does not emit TCP RST before the peer reads the response.
  if (!socket.destroyed && typeof socket.resume === "function") {
    socket.resume();
  }
  let ended = false;
  try {
    if (!socket.destroyed && socket.writable) {
      socket.end(payload);
      ended = true;
    }
  } catch {
    ended = false;
  }
  if (!ended) {
    try {
      socket.destroy();
    } catch {
      /* Best effort. */
    }
    return;
  }
  const destroyTimer = setTimeout(() => {
    try {
      if (!socket.destroyed) socket.destroy();
    } catch {
      /* Best effort. */
    }
  }, Math.max(20, destroyDelayMs));
  if (typeof destroyTimer.unref === "function") {
    destroyTimer.unref();
  }
  socket.once("close", () => clearTimeout(destroyTimer));
}

function writeRawHttpResponse(
  socket: net.Socket | import("node:stream").Duplex,
  status: number,
  headers: Record<string, string | string[]>,
  body?: Buffer,
  destroyDelayMs?: number,
): void {
  const safeStatus = Number.isInteger(status) && status >= 100 && status <= 599 ? status : 502;
  const lines: string[] = [`HTTP/1.1 ${safeStatus} ${httpStatusText(safeStatus)}`];
  let hasConnection = false;
  for (const [k, v] of Object.entries(headers)) {
    if (v === undefined) continue;
    if (/[\r\n]/.test(k)) continue;
    const lower = k.toLowerCase();
    if (lower === "connection") hasConnection = true;
    if (Array.isArray(v)) {
      for (const item of v) {
        if (typeof item === "string" && !/[\r\n]/.test(item)) {
          lines.push(`${k}: ${item}`);
        }
      }
    } else if (typeof v === "string" && !/[\r\n]/.test(v)) {
      lines.push(`${k}: ${v}`);
    }
  }
  if (!hasConnection) {
    lines.push("Connection: close");
  }
  lines.push("", "");
  const headBuf = Buffer.from(lines.join("\r\n"), "latin1");
  const fullPayload = body && body.length > 0 ? Buffer.concat([headBuf, body]) : headBuf;
  endSocketCleanly(socket, fullPayload, destroyDelayMs);
}

function writeSocketError(
  socket: net.Socket | import("node:stream").Duplex,
  status: number,
  code: string,
  message: string,
  destroyDelayMs?: number,
): void {
  const body = Buffer.from(
    JSON.stringify({
      ok: false,
      proxy: WEB_EGRESS_PROXY_MARKER,
      error: code,
      message,
    }),
    "utf-8",
  );
  const headers: Record<string, string> = {
    "X-OpenHubBot-Egress-Denied": code,
    "Content-Type": "application/json",
    "Content-Length": String(body.length),
    "Cache-Control": "no-store",
    Connection: "close",
  };
  if (status === 407) {
    headers["Proxy-Authenticate"] = 'Basic realm="openhubbot-egress"';
  }
  writeRawHttpResponse(socket, status, headers, body, destroyDelayMs);
}

function connectionHasToken(headerVal: string | string[] | undefined, token: string): boolean {
  const target = token.toLowerCase();
  const raw = Array.isArray(headerVal) ? headerVal.join(",") : String(headerVal ?? "");
  return raw
    .split(",")
    .map((part) => part.trim().toLowerCase())
    .includes(target);
}

function isUpgradeRequest(headers: http.IncomingHttpHeaders): boolean {
  const upgrade = headers["upgrade"];
  const hasUpgrade =
    typeof upgrade === "string"
      ? upgrade.trim().length > 0
      : Array.isArray(upgrade) && upgrade.some((v) => v.trim().length > 0);
  return hasUpgrade && connectionHasToken(headers["connection"], "upgrade");
}

const HTTP_TOKEN_RE = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/;
const REQUEST_LINE_CTL_RE = /[\x00-\x1f\x7f]/;
const HEADER_VALUE_CTL_RE = /[\x00-\x08\x0a-\x1f\x7f]/;

function validateRawHeaderPrefixBytes(buf: Buffer, scanLimit: number, isCompleteHead: boolean): void {
  for (let i = 0; i < scanLimit; i += 1) {
    const b = buf[i];
    if (b === 0x0a) {
      if (i === 0 || buf[i - 1] !== 0x0d) {
        throw new EgressPolicyError(400, "invalid_request", "단독 LF(\\n)는 허용되지 않습니다.");
      }
      continue;
    }
    if (b === 0x0d) {
      if (i + 1 < scanLimit) {
        if (buf[i + 1] !== 0x0a) {
          throw new EgressPolicyError(400, "invalid_request", "단독 CR(\\r)는 허용되지 않습니다.");
        }
      } else if (isCompleteHead) {
        throw new EgressPolicyError(400, "invalid_request", "단독 CR(\\r)는 허용되지 않습니다.");
      }
      continue;
    }
    if (b === 0x00 || (b < 0x20 && b !== 0x09) || b === 0x7f) {
      throw new EgressPolicyError(400, "invalid_request", "요청 헤더에 허용되지 않은 제어 문자가 포함되어 있습니다.");
    }
  }
}

function parseRawHttpHeadBlock(
  headText: string,
  maxHeaders: number = DEFAULT_MAX_REQUEST_HEADERS,
): IncomingProxyRequest {
  if (!headText) {
    throw new EgressPolicyError(400, "invalid_request", "HTTP 요청 헤더가 비어 있습니다.");
  }
  const lines = headText.split("\r\n");
  const requestLine = lines[0] ?? "";
  if (!requestLine || REQUEST_LINE_CTL_RE.test(requestLine)) {
    throw new EgressPolicyError(400, "invalid_request", "HTTP 요청 라인 형식이 올바르지 않습니다.");
  }
  const parts = requestLine.split(" ");
  if (parts.length !== 3 || !parts[0] || !parts[1] || !/^HTTP\/1\.[01]$/.test(parts[2])) {
    throw new EgressPolicyError(400, "invalid_request", "HTTP 요청 형식이 올바르지 않습니다.");
  }
  if (!HTTP_TOKEN_RE.test(parts[0])) {
    throw new EgressPolicyError(400, "invalid_request", "HTTP 메서드가 올바르지 않습니다.");
  }
  const method = parts[0].toUpperCase();
  const url = parts[1];
  const httpVersion = parts[2].slice(5);

  const headerCount = lines.length - 1;
  if (headerCount > maxHeaders) {
    throw new EgressPolicyError(431, "request_too_large", "요청 헤더 개수가 허용 상한을 초과했습니다.");
  }

  const headers: http.IncomingHttpHeaders = {};
  let seenContentLength: string | null = null;
  let hasTransferEncoding = false;

  for (let i = 1; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line) {
      throw new EgressPolicyError(400, "invalid_request", "HTTP 헤더에 빈 줄이 포함되어 있습니다.");
    }
    // RFC 9112 §5.2: obs-fold leading whitespace is strictly rejected.
    if (line[0] === " " || line[0] === "\t") {
      throw new EgressPolicyError(400, "invalid_request", "obs-fold 헤더 연속 줄은 허용되지 않습니다.");
    }
    // Reject bare CR/LF, NUL, and control characters (HTAB 0x09 permitted in header values).
    if (HEADER_VALUE_CTL_RE.test(line)) {
      throw new EgressPolicyError(400, "invalid_request", "HTTP 헤더에 허용되지 않은 제어 문자가 포함되어 있습니다.");
    }
    const colonIdx = line.indexOf(":");
    if (colonIdx <= 0) {
      throw new EgressPolicyError(400, "invalid_request", "HTTP 헤더 형식이 올바르지 않습니다.");
    }
    const rawName = line.slice(0, colonIdx);
    // Rejects any whitespace before colon and any non-token character.
    if (!HTTP_TOKEN_RE.test(rawName)) {
      throw new EgressPolicyError(400, "invalid_request", "HTTP 헤더 이름이 올바르지 않습니다.");
    }
    const name = rawName.toLowerCase();
    const value = line.slice(colonIdx + 1).replace(/^[ \t]+|[ \t]+$/g, "");
    if (name === "content-length") {
      if (seenContentLength !== null) {
        throw new EgressPolicyError(400, "invalid_request", "중복된 Content-Length 헤더는 허용되지 않습니다.");
      }
      seenContentLength = value;
      headers[name] = value;
      continue;
    }
    if (name === "transfer-encoding") {
      hasTransferEncoding = true;
    }
    const existing = headers[name];
    if (existing === undefined) {
      headers[name] = value;
    } else if (
      name === "host" ||
      name === "proxy-authorization" ||
      name === "authorization" ||
      name === "upgrade"
    ) {
      throw new EgressPolicyError(400, "invalid_request", `중복된 ${name} 헤더는 허용되지 않습니다.`);
    } else if (Array.isArray(existing)) {
      existing.push(value);
    } else {
      headers[name] = [existing, value];
    }
  }

  // RFC 9112 §6.3 request-smuggling defenses:
  // 1) Transfer-Encoding + Content-Length conflict MUST be rejected with 400 + close.
  if (hasTransferEncoding && seenContentLength !== null) {
    throw new EgressPolicyError(400, "invalid_request", "Transfer-Encoding과 Content-Length를 함께 사용할 수 없습니다.");
  }
  // 2) Any Transfer-Encoding is unsupported on this proxy (reject 501 + close).
  if (hasTransferEncoding) {
    throw new EgressPolicyError(501, "transfer_encoding_not_supported", "Transfer-Encoding 요청은 지원하지 않습니다.");
  }
  // 3) Strict Content-Length validation + reject non-zero Content-Length on GET/HEAD/CONNECT.
  if (seenContentLength !== null) {
    if (!/^\d+$/.test(seenContentLength)) {
      throw new EgressPolicyError(400, "invalid_request", "Content-Length 형식이 올바르지 않습니다.");
    }
    const parsedLength = Number(seenContentLength);
    if (!Number.isSafeInteger(parsedLength) || parsedLength < 0) {
      throw new EgressPolicyError(400, "invalid_request", "Content-Length 값이 올바르지 않습니다.");
    }
    if ((method === "GET" || method === "HEAD" || method === "CONNECT") && parsedLength > 0) {
      throw new EgressPolicyError(400, "invalid_request", `${method} 요청에는 0보다 큰 Content-Length를 허용하지 않습니다.`);
    }
  }
  // 4) RFC 9112 §3.2: HTTP/1.1 requests MUST carry a non-empty Host header.
  if (httpVersion === "1.1") {
    const hostVal = typeof headers["host"] === "string" ? headers["host"].trim() : "";
    if (!hostVal) {
      throw new EgressPolicyError(400, "invalid_request", "HTTP/1.1 요청에는 Host 헤더가 필요합니다.");
    }
  }

  return { method, url, httpVersion, headers };
}

function readRawHttpRequestHead(
  socket: net.Socket,
  headerTimeoutMs: number,
  maxHeaderBytes: number,
  maxHeaders: number,
): Promise<{ req: IncomingProxyRequest; head: Buffer } | null> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    let total = 0;
    let settled = false;

    const cleanup = () => {
      clearTimeout(timer);
      socket.removeListener("data", onData);
      socket.removeListener("end", onEnd);
      socket.removeListener("close", onClose);
      socket.removeListener("error", onError);
    };
    const finishResolve = (val: { req: IncomingProxyRequest; head: Buffer } | null) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(val);
    };
    const finishReject = (err: unknown) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(err);
    };

    const timer = setTimeout(() => {
      finishReject(new EgressPolicyError(408, "header_timeout", "요청 헤더 수신 시간이 초과되었습니다."));
    }, Math.max(20, headerTimeoutMs));

    const onData = (chunk: Buffer | string) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      chunks.push(buf);
      total += buf.length;
      const combined = chunks.length === 1 ? chunks[0] : Buffer.concat(chunks);
      const delimIdx = combined.indexOf("\r\n\r\n");
      if (delimIdx >= 0) {
        if (delimIdx > maxHeaderBytes) {
          finishReject(new EgressPolicyError(431, "request_too_large", "요청 헤더가 너무 큽니다."));
          return;
        }
        try {
          validateRawHeaderPrefixBytes(combined, delimIdx, true);
          const req = parseRawHttpHeadBlock(
            combined.subarray(0, delimIdx).toString("latin1"),
            maxHeaders,
          );
          const head = combined.subarray(delimIdx + 4);
          finishResolve({ req, head });
        } catch (err) {
          finishReject(err);
        }
        return;
      }
      if (total > maxHeaderBytes) {
        finishReject(new EgressPolicyError(431, "request_too_large", "요청 헤더가 너무 큽니다."));
        return;
      }
      try {
        validateRawHeaderPrefixBytes(combined, combined.length, false);
      } catch (err) {
        finishReject(err);
      }
    };

    const onEnd = () => {
      if (total === 0) {
        finishResolve(null);
      } else {
        finishReject(new EgressPolicyError(400, "invalid_request", "불완전한 HTTP 요청입니다."));
      }
    };
    const onClose = () => {
      finishResolve(null);
    };
    const onError = () => {
      finishResolve(null);
    };

    socket.on("data", onData);
    socket.on("end", onEnd);
    socket.on("close", onClose);
    socket.on("error", onError);
  });
}

function readRawHttpBody(
  socket: net.Socket,
  headers: http.IncomingHttpHeaders,
  initialHead: Buffer,
  maxBytes: number,
  timeoutMs: number,
  signal?: AbortSignal,
): Promise<Buffer> {
  if (headers["transfer-encoding"] !== undefined) {
    return Promise.reject(
      new EgressPolicyError(501, "transfer_encoding_not_supported", "Transfer-Encoding 요청은 지원하지 않습니다."),
    );
  }
  const clRaw = typeof headers["content-length"] === "string" ? headers["content-length"].trim() : "";

  if (!clRaw) {
    if (initialHead.length > 0) {
      return Promise.reject(
        new EgressPolicyError(400, "invalid_request", "본문이 없는 요청 뒤에 추가 바이트가 포함되었습니다."),
      );
    }
    return Promise.resolve(Buffer.alloc(0));
  }

  if (!/^\d+$/.test(clRaw)) {
    return Promise.reject(new EgressPolicyError(400, "invalid_request", "Content-Length 형식이 올바르지 않습니다."));
  }
  const declared = Number(clRaw);
  if (!Number.isSafeInteger(declared) || declared < 0) {
    return Promise.reject(new EgressPolicyError(400, "invalid_request", "Content-Length 값이 올바르지 않습니다."));
  }
  if (declared > maxBytes) {
    return Promise.reject(new EgressPolicyError(413, "request_too_large", "요청 본문이 너무 큽니다."));
  }
  if (initialHead.length > declared) {
    return Promise.reject(
      new EgressPolicyError(400, "invalid_request", "Content-Length를 초과하는 파이프라이닝 바이트는 허용되지 않습니다."),
    );
  }
  if (declared === 0) {
    return Promise.resolve(Buffer.alloc(0));
  }
  if (initialHead.length === declared) {
    return Promise.resolve(initialHead);
  }

  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new EgressPolicyError(499, "client_aborted", "클라이언트 연결이 중단되었습니다."));
      return;
    }
    const chunks: Buffer[] = initialHead.length > 0 ? [initialHead] : [];
    let total = initialHead.length;
    let settled = false;

    const cleanup = () => {
      clearTimeout(timer);
      socket.removeListener("data", onData);
      socket.removeListener("end", onPrematureEnd);
      socket.removeListener("close", onPrematureEnd);
      socket.removeListener("error", onPrematureEnd);
      signal?.removeEventListener("abort", onAbort);
    };
    const finishOk = (buf: Buffer) => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(buf);
    };
    const finishErr = (err: unknown) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(err);
    };
    const timer = setTimeout(() => {
      finishErr(new EgressPolicyError(408, "upstream_timeout", "요청 본문 수신 시간이 초과되었습니다."));
    }, Math.max(20, timeoutMs));

    const onAbort = () => {
      finishErr(new EgressPolicyError(499, "client_aborted", "클라이언트 연결이 중단되었습니다."));
    };
    const onData = (chunk: Buffer | string) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      chunks.push(buf);
      total += buf.length;
      if (total > declared) {
        finishErr(
          new EgressPolicyError(400, "invalid_request", "Content-Length를 초과하는 파이프라이닝 바이트는 허용되지 않습니다."),
        );
        return;
      }
      if (total === declared) {
        finishOk(Buffer.concat(chunks));
      }
    };
    const onPrematureEnd = () => {
      finishErr(new EgressPolicyError(400, "invalid_request", "요청 본문이 불완전합니다."));
    };

    signal?.addEventListener("abort", onAbort, { once: true });
    socket.on("data", onData);
    socket.on("end", onPrematureEnd);
    socket.on("close", onPrematureEnd);
    socket.on("error", onPrematureEnd);
  });
}

function isRedirectStatus(status: number): boolean {
  return status === 301 || status === 302 || status === 303 || status === 307 || status === 308;
}

function parseProxyHttpUrl(req: Pick<IncomingProxyRequest, "url" | "headers">): URL {
  const rawUrl = String(req.url ?? "").trim();
  if (!rawUrl) {
    throw new EgressPolicyError(400, "invalid_url", "요청 URL이 비어 있습니다.");
  }
  let parsed: URL;
  try {
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(rawUrl)) {
      parsed = new URL(rawUrl);
    } else {
      const hostHeader = String(req.headers.host ?? "").trim();
      if (!hostHeader) {
        throw new EgressPolicyError(400, "invalid_url", "대상 Host 헤더가 없습니다.");
      }
      parsed = new URL(`http://${hostHeader}${rawUrl.startsWith("/") ? rawUrl : `/${rawUrl}`}`);
    }
  } catch (error) {
    if (error instanceof EgressPolicyError) throw error;
    throw new EgressPolicyError(400, "invalid_url", "요청 URL 형식이 올바르지 않습니다.");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new EgressPolicyError(403, "invalid_url", "http 또는 https 스킴만 허용됩니다.");
  }
  if (parsed.username || parsed.password) {
    throw new EgressPolicyError(403, "invalid_url", "URL에 자격증명을 포함할 수 없습니다.");
  }
  return parsed;
}

interface ForwardedResponse {
  status: number;
  headers: http.IncomingHttpHeaders;
  body: Buffer;
}

function sendPinnedHttpOnce(
  target: ValidatedEgressTarget,
  parsedUrl: URL,
  method: string,
  headers: Record<string, string | string[]>,
  body: Buffer,
  timeoutMs: number,
  maxResponseBytes: number,
  connectOverrideFn?: WebEgressProxyOptions["connectOverrideFn"],
  signal?: AbortSignal,
): Promise<ForwardedResponse> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new EgressPolicyError(499, "client_aborted", "클라이언트 연결이 중단되었습니다."));
      return;
    }

    const isHttps = parsedUrl.protocol === "https:";
    const dial = connectOverrideFn?.(target) ?? { host: target.address, port: target.port };
    const mod = isHttps ? https : http;

    const reqHeaders: Record<string, string | string[]> = {
      ...headers,
      host: parsedUrl.host,
    };
    if (body.length > 0 && !("content-length" in reqHeaders)) {
      reqHeaders["content-length"] = String(body.length);
    }

    let settled = false;
    let upstreamReq: http.ClientRequest | null = null;
    let upstreamRes: http.IncomingMessage | null = null;

    const finish = (fn: () => void) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      signal?.removeEventListener("abort", onAbort);
      fn();
    };

    const onAbort = () => {
      try { upstreamRes?.destroy(); } catch { /* Best effort. */ }
      try { upstreamReq?.destroy(); } catch { /* Best effort. */ }
      finish(() =>
        reject(new EgressPolicyError(499, "client_aborted", "클라이언트 연결이 중단되었습니다.")),
      );
    };
    signal?.addEventListener("abort", onAbort, { once: true });

    const timer = setTimeout(() => {
      try { upstreamRes?.destroy(); } catch { /* Best effort. */ }
      try { upstreamReq?.destroy(); } catch { /* Best effort. */ }
      finish(() =>
        reject(new EgressPolicyError(504, "upstream_timeout", "대상 서버 응답 시간이 초과되었습니다.")),
      );
    }, Math.max(1, timeoutMs));

    const dialFamily = dial.host.includes(":") ? 6 : 4;
    const pinnedLookup = (
      (_h: string, o: unknown, cb: unknown) => {
        if (typeof o === "function") {
          (o as (err: null, addr: string, fam: number) => void)(null, dial.host, dialFamily);
        } else if (o && typeof o === "object" && (o as { all?: boolean }).all) {
          (cb as (err: null, list: Array<{ address: string; family: number }>) => void)(null, [
            { address: dial.host, family: dialFamily },
          ]);
        } else {
          (cb as (err: null, addr: string, fam: number) => void)(null, dial.host, dialFamily);
        }
      }
    ) as never;

    const requestOptions: http.RequestOptions = {
      method,
      host: dial.host,
      port: dial.port,
      path: `${parsedUrl.pathname}${parsedUrl.search}`,
      headers: reqHeaders,
      agent: false,
      lookup: pinnedLookup,
    };
    if (isHttps) {
      (requestOptions as https.RequestOptions).servername = target.host;
    }

    try {
      upstreamReq = mod.request(requestOptions, (res) => {
        upstreamRes = res;
        if (settled || signal?.aborted) {
          res.destroy();
          return;
        }
        const status = res.statusCode ?? 502;
        const contentLenHeader = res.headers["content-length"];
        const declaredLen = typeof contentLenHeader === "string" ? Number(contentLenHeader) : NaN;
        if (Number.isFinite(declaredLen) && declaredLen > maxResponseBytes) {
          res.destroy();
          finish(() =>
            reject(new EgressPolicyError(502, "response_too_large", "응답 크기가 허용 상한을 초과했습니다.")),
          );
          return;
        }

        const chunks: Buffer[] = [];
        let total = 0;
        res.on("data", (chunk: Buffer | string) => {
          const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
          total += buf.length;
          if (total > maxResponseBytes) {
            res.destroy();
            finish(() =>
              reject(new EgressPolicyError(502, "response_too_large", "응답 크기가 허용 상한을 초과했습니다.")),
            );
            return;
          }
          chunks.push(buf);
        });
        res.on("end", () => {
          finish(() => resolve({ status, headers: res.headers, body: Buffer.concat(chunks) }));
        });
        res.on("error", () => {
          finish(() =>
            reject(new EgressPolicyError(502, "upstream_fetch_failed", "대상 서버 응답을 읽지 못했습니다.")),
          );
        });
      });
    } catch {
      finish(() => reject(new EgressPolicyError(502, "upstream_fetch_failed", "대상 서버에 연결하지 못했습니다.")));
      return;
    }

    upstreamReq.on("error", (error: NodeJS.ErrnoException) => {
      if (error?.code === "ETIMEDOUT") {
        finish(() =>
          reject(new EgressPolicyError(504, "upstream_timeout", "대상 서버 응답 시간이 초과되었습니다.")),
        );
      } else {
        finish(() =>
          reject(new EgressPolicyError(502, "upstream_fetch_failed", "대상 서버에 연결하지 못했습니다.")),
        );
      }
    });

    if (body.length > 0) upstreamReq.write(body);
    upstreamReq.end();
  });
}

function pipeWithByteLimit(
  src: net.Socket | import("node:stream").Duplex,
  dst: net.Socket | import("node:stream").Duplex,
  maxBytes: number,
  onTotal: (delta: number) => void,
  onExceeded: () => void,
): void {
  let transferred = 0;
  src.on("data", (chunk: Buffer | string) => {
    const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    transferred += buf.length;
    onTotal(buf.length);
    if (transferred > maxBytes) {
      onExceeded();
      return;
    }
    if (!dst.destroyed) {
      const ok = dst.write(buf);
      if (!ok) {
        src.pause();
        dst.once("drain", () => {
          if (!src.destroyed) src.resume();
        });
      }
    }
  });
  src.on("end", () => {
    if (!dst.destroyed) dst.end();
  });
}

/**
 * Create and start a standalone external SSRF-pinning egress proxy server.
 */
export async function createWebEgressProxyServer(
  opts: WebEgressProxyOptions = {},
): Promise<WebEgressProxyHandle> {
  const listenHost = opts.listenHost ?? "127.0.0.1";
  const listenPort = opts.listenPort ?? 0;
  const maxResponseBytes = Math.max(1024, opts.maxResponseBytes ?? DEFAULT_MAX_RESPONSE_BYTES);
  const maxTunnelBytes = Math.max(1024, opts.maxTunnelBytes ?? DEFAULT_MAX_TUNNEL_BYTES);
  const requestTimeoutMs = Math.max(100, opts.requestTimeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS);
  const headerTimeoutMs = Math.max(20, opts.headerTimeoutMs ?? DEFAULT_HEADER_TIMEOUT_MS);
  const maxHeaderBytes = Math.max(256, opts.maxHeaderBytes ?? DEFAULT_MAX_REQUEST_HEADER_BYTES);
  const maxHeaders = Math.max(1, opts.maxHeaders ?? DEFAULT_MAX_REQUEST_HEADERS);
  const maxTunnelDurationMs = Math.max(
    100,
    opts.maxTunnelDurationMs ?? Math.max(requestTimeoutMs, DEFAULT_MAX_TUNNEL_DURATION_MS),
  );
  const maxConnections = Math.max(1, opts.maxConnections ?? DEFAULT_MAX_CONNECTIONS);
  const maxRedirects = Math.max(0, opts.maxRedirects ?? DEFAULT_MAX_REDIRECTS);
  const followRedirects = opts.followRedirects !== false;
  const connectAllowedPorts = opts.connectAllowedPorts && opts.connectAllowedPorts.length > 0
    ? opts.connectAllowedPorts
    : [...DEFAULT_CONNECT_ALLOWED_PORTS];
  const proxyAuthToken = (opts.proxyAuthToken ?? "").trim() || undefined;
  const allowedMethods = opts.allowedMethods
    ? new Set(opts.allowedMethods.map((m) => m.trim().toUpperCase()).filter(Boolean))
    : null;

  let activeConnections = 0;

  const emitAudit = (event: EgressAuditEvent) => {
    try {
      opts.onAudit?.(event);
    } catch {
      /* Never break proxy flow on audit hook failure. */
    }
  };

  const validationBase: EgressValidationOptions = {
    allowedPorts: opts.allowedPorts,
    allowedHosts: opts.allowedHosts,
    allowedOrigins: opts.allowedOrigins,
    blockedHosts: opts.blockedHosts,
    blockedIps: opts.blockedIps,
    lookupFn: opts.lookupFn,
  };

  const openSockets = new Set<net.Socket>();

  const handleHttpRequest = async (
    req: IncomingProxyRequest,
    clientSocket: net.Socket,
    initialHead: Buffer,
  ) => {
    const started = Date.now();
    const method = String(req.method ?? "GET").toUpperCase();
    let auditScheme = "http:";
    let auditHost = "";
    let auditPort = 80;
    let auditPathHash = hashEgressPathForLog("/");
    let resolvedIp: string | null = null;
    let responseSent = false;

    const sendJsonError = (status: number, code: string, message: string) => {
      emitAudit({
        ts: new Date().toISOString(),
        kind: "http",
        method,
        scheme: auditScheme,
        host: auditHost,
        port: auditPort,
        path_hash: auditPathHash,
        resolved_ip: resolvedIp,
        decision: "deny",
        reason: code,
        status,
        duration_ms: Date.now() - started,
      });
      if (!responseSent) {
        responseSent = true;
        writeSocketError(clientSocket, status, code, message);
      } else {
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
      }
    };

    // Reject pipelined or smuggled trailing bytes after GET/HEAD header block.
    if ((method === "GET" || method === "HEAD") && initialHead.length > 0) {
      sendJsonError(400, "invalid_request", "GET/HEAD 요청 뒤에 파이프라이닝 또는 추가 바이트를 포함할 수 없습니다.");
      return;
    }

    if (!verifyProxyAuth(req, proxyAuthToken)) {
      sendJsonError(407, "proxy_auth_required", "프록시 인증이 필요합니다.");
      return;
    }

    if (activeConnections >= maxConnections) {
      sendJsonError(503, "proxy_busy", "프록시 동시 연결 상한에 도달했습니다.");
      return;
    }
    activeConnections += 1;

    const requestAbort = new AbortController();
    let unexpectedPipelinedData = false;
    const onClientAbort = () => {
      if (!responseSent && !requestAbort.signal.aborted) {
        requestAbort.abort();
      }
    };
    const onUnexpectedPipelinedData = () => {
      if (!responseSent && !requestAbort.signal.aborted) {
        unexpectedPipelinedData = true;
        requestAbort.abort();
      }
    };
    clientSocket.once("close", onClientAbort);
    clientSocket.once("error", onClientAbort);
    if (method === "GET" || method === "HEAD") {
      clientSocket.on("data", onUnexpectedPipelinedData);
    }
    if (clientSocket.destroyed) {
      requestAbort.abort();
    }

    try {
      if (allowedMethods && !allowedMethods.has(method)) {
        sendJsonError(405, "method_not_allowed", "허용되지 않은 HTTP 메서드입니다.");
        return;
      }

      let currentUrl = parseProxyHttpUrl(req);
      auditScheme = currentUrl.protocol;
      auditHost = normalizeHost(currentUrl.hostname);
      auditPort = currentUrl.port
        ? Number(currentUrl.port)
        : currentUrl.protocol === "https:"
          ? 443
          : 80;
      auditPathHash = hashEgressPathForLog(currentUrl.pathname || "/");

      const body = method === "GET" || method === "HEAD"
        ? Buffer.alloc(0)
        : await readRawHttpBody(
            clientSocket,
            req.headers,
            initialHead,
            maxResponseBytes,
            requestTimeoutMs,
            requestAbort.signal,
          );

      const cleanHeaders = stripRequestHeaders(req.headers, false);
      const deadline = Date.now() + requestTimeoutMs;
      let currentMethod = method;
      let currentBody = body;
      let redirects = 0;

      while (true) {
        if (requestAbort.signal.aborted || clientSocket.destroyed) {
          throw new EgressPolicyError(499, "client_aborted", "클라이언트 연결이 중단되었습니다.");
        }
        const remaining = deadline - Date.now();
        if (remaining <= 0) {
          throw new EgressPolicyError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
        }
        const hopPort = currentUrl.port
          ? Number(currentUrl.port)
          : currentUrl.protocol === "https:"
            ? 443
            : 80;
        auditScheme = currentUrl.protocol;
        auditHost = normalizeHost(currentUrl.hostname);
        auditPort = hopPort;
        auditPathHash = hashEgressPathForLog(currentUrl.pathname || "/");

        const target = await resolveAndValidateEgressTarget(currentUrl.hostname, hopPort, {
          ...validationBase,
          protocol: currentUrl.protocol as "http:" | "https:",
        });
        resolvedIp = target.address;
        if (requestAbort.signal.aborted || clientSocket.destroyed) {
          throw new EgressPolicyError(499, "client_aborted", "클라이언트 연결이 중단되었습니다.");
        }

        const upstream = await sendPinnedHttpOnce(
          target,
          currentUrl,
          currentMethod,
          cleanHeaders,
          currentBody,
          remaining,
          maxResponseBytes,
          opts.connectOverrideFn,
          requestAbort.signal,
        );

        if (isRedirectStatus(upstream.status) && upstream.headers.location) {
          const locRaw = String(upstream.headers.location);
          let nextUrl: URL;
          try {
            nextUrl = new URL(locRaw, currentUrl);
          } catch {
            throw new EgressPolicyError(403, "invalid_url", "리다이렉트 URL이 올바르지 않습니다.");
          }
          if (nextUrl.protocol !== "http:" && nextUrl.protocol !== "https:") {
            throw new EgressPolicyError(403, "invalid_url", "허용되지 않은 리다이렉트 스킴입니다.");
          }
          if (nextUrl.username || nextUrl.password) {
            throw new EgressPolicyError(403, "invalid_url", "리다이렉트 URL에 자격증명이 포함되었습니다.");
          }
          const nextPort = nextUrl.port
            ? Number(nextUrl.port)
            : nextUrl.protocol === "https:"
              ? 443
              : 80;
          await resolveAndValidateEgressTarget(nextUrl.hostname, nextPort, {
            ...validationBase,
            protocol: nextUrl.protocol as "http:" | "https:",
          });

          if (followRedirects && (currentMethod === "GET" || currentMethod === "HEAD" || upstream.status === 303)) {
            if (redirects >= maxRedirects) {
              throw new EgressPolicyError(502, "too_many_redirects", "리다이렉트 횟수 상한을 초과했습니다.");
            }
            if (upstream.status === 303 && currentMethod !== "HEAD") {
              currentMethod = "GET";
              currentBody = Buffer.alloc(0);
            }
            currentUrl = nextUrl;
            redirects += 1;
            continue;
          }
        }

        const outHeaders: Record<string, string | string[]> = {};
        for (const [k, v] of Object.entries(upstream.headers)) {
          if (v === undefined) continue;
          const lower = k.toLowerCase();
          if (lower === "transfer-encoding" || lower === "connection" || lower === "keep-alive") continue;
          outHeaders[k] = v;
        }
        outHeaders["content-length"] = String(upstream.body.length);
        outHeaders["connection"] = "close";

        emitAudit({
          ts: new Date().toISOString(),
          kind: "http",
          method: currentMethod,
          scheme: auditScheme,
          host: target.host,
          port: target.port,
          path_hash: auditPathHash,
          resolved_ip: target.address,
          decision: "allow",
          status: upstream.status,
          duration_ms: Date.now() - started,
          bytes: upstream.body.length,
        });

        responseSent = true;
        writeRawHttpResponse(
          clientSocket,
          upstream.status,
          outHeaders,
          currentMethod === "HEAD" ? undefined : upstream.body,
        );
        return;
      }
    } catch (error) {
      if (unexpectedPipelinedData && !clientSocket.destroyed) {
        sendJsonError(400, "invalid_request", "GET/HEAD 요청 뒤에 파이프라이닝 또는 추가 바이트를 포함할 수 없습니다.");
      } else if (error instanceof EgressPolicyError && error.code === "client_aborted") {
        emitAudit({
          ts: new Date().toISOString(),
          kind: "http",
          method,
          scheme: auditScheme,
          host: auditHost,
          port: auditPort,
          path_hash: auditPathHash,
          resolved_ip: resolvedIp,
          decision: "deny",
          reason: "client_aborted",
          status: 499,
          duration_ms: Date.now() - started,
        });
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
      } else if (error instanceof EgressPolicyError) {
        sendJsonError(error.status, error.code, error.message);
      } else {
        sendJsonError(502, "upstream_fetch_failed", "프록시 요청 처리에 실패했습니다.");
      }
    } finally {
      clientSocket.removeListener("close", onClientAbort);
      clientSocket.removeListener("error", onClientAbort);
      clientSocket.removeListener("data", onUnexpectedPipelinedData);
      activeConnections = Math.max(0, activeConnections - 1);
    }
  };

  // HTTPS CONNECT tunneling via pinned TCP connect (port 443 default, opaque TLS:
  // enforces pinned IP, proxy auth, byte/duration/connection caps, fail-closed).
  const handleConnectRequest = async (
    req: IncomingProxyRequest,
    clientSocket: net.Socket,
    head: Buffer,
  ) => {
    const started = Date.now();
    const authority = parseAuthority(String(req.url ?? ""), 443);

    if (!verifyProxyAuth(req, proxyAuthToken)) {
      emitAudit({
        ts: new Date().toISOString(),
        kind: "connect",
        method: "CONNECT",
        scheme: "https:",
        host: authority ? normalizeHost(authority.host) : "",
        port: authority ? authority.port : 0,
        path_hash: hashEgressPathForLog("/"),
        resolved_ip: null,
        decision: "deny",
        reason: "proxy_auth_required",
        status: 407,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, 407, "proxy_auth_required", "프록시 인증이 필요합니다.");
      return;
    }

    if (!authority) {
      emitAudit({
        ts: new Date().toISOString(),
        kind: "connect",
        method: "CONNECT",
        scheme: "https:",
        host: "",
        port: 0,
        path_hash: hashEgressPathForLog("/"),
        resolved_ip: null,
        decision: "deny",
        reason: "invalid_url",
        status: 400,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, 400, "invalid_url", "유효하지 않은 CONNECT 대상입니다.");
      return;
    }

    if (activeConnections >= maxConnections) {
      emitAudit({
        ts: new Date().toISOString(),
        kind: "connect",
        method: "CONNECT",
        scheme: "https:",
        host: normalizeHost(authority.host),
        port: authority.port,
        path_hash: hashEgressPathForLog("/"),
        resolved_ip: null,
        decision: "deny",
        reason: "proxy_busy",
        status: 503,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, 503, "proxy_busy", "프록시 동시 연결 상한에 도달했습니다.");
      return;
    }

    activeConnections += 1;
    let released = false;
    const releaseConn = () => {
      if (released) return;
      released = true;
      activeConnections = Math.max(0, activeConnections - 1);
    };

    let clientAborted = clientSocket.destroyed;
    const preConnectChunks: Buffer[] = head && head.length > 0 ? [head] : [];
    let preConnectBytes = head ? head.length : 0;
    const onPreConnectData = (chunk: Buffer | string) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      preConnectBytes += buf.length;
      if (preConnectBytes > maxTunnelBytes) {
        clientAborted = true;
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
        return;
      }
      preConnectChunks.push(buf);
    };
    const onPreConnectAbort = () => {
      clientAborted = true;
    };
    const cleanupPreConnect = () => {
      clientSocket.removeListener("data", onPreConnectData);
      clientSocket.removeListener("close", onPreConnectAbort);
      clientSocket.removeListener("error", onPreConnectAbort);
    };
    clientSocket.on("data", onPreConnectData);
    clientSocket.once("close", onPreConnectAbort);
    clientSocket.once("error", onPreConnectAbort);

    if (preConnectBytes > maxTunnelBytes || clientAborted) {
      cleanupPreConnect();
      releaseConn();
      try { clientSocket.destroy(); } catch { /* Best effort. */ }
      return;
    }

    try {
      const target = await resolveAndValidateEgressTarget(authority.host, authority.port, {
        ...validationBase,
        allowedPorts: connectAllowedPorts,
        protocol: "https:",
      });
      if (clientAborted || clientSocket.destroyed) {
        cleanupPreConnect();
        releaseConn();
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
        return;
      }

      const dial = opts.connectOverrideFn?.(target) ?? { host: target.address, port: target.port };
      const upstreamSocket = net.connect({ host: dial.host, port: dial.port });

      let connected = false;
      let tornDown = false;
      let totalBytes = 0;
      const teardown = () => {
        if (tornDown) return;
        tornDown = true;
        cleanupPreConnect();
        clearTimeout(connectTimer);
        clearTimeout(hardLifetimeTimer);
        releaseConn();
        try { upstreamSocket.setTimeout(0); } catch { /* Best effort. */ }
        try { upstreamSocket.destroy(); } catch { /* Best effort. */ }
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
      };

      const connectTimer = setTimeout(() => {
        if (!connected && !tornDown) {
          tornDown = true;
          cleanupPreConnect();
          clearTimeout(hardLifetimeTimer);
          releaseConn();
          try { upstreamSocket.setTimeout(0); } catch { /* Best effort. */ }
          try { upstreamSocket.destroy(); } catch { /* Best effort. */ }
          writeSocketError(clientSocket, 504, "upstream_timeout", "CONNECT 연결 시간이 초과되었습니다.");
        }
      }, requestTimeoutMs);

      const hardLifetimeTimer = setTimeout(teardown, maxTunnelDurationMs);
      upstreamSocket.setTimeout(requestTimeoutMs, teardown);

      upstreamSocket.once("connect", () => {
        if (tornDown || clientAborted || clientSocket.destroyed) {
          teardown();
          return;
        }
        connected = true;
        clearTimeout(connectTimer);
        cleanupPreConnect();
        emitAudit({
          ts: new Date().toISOString(),
          kind: "connect",
          method: "CONNECT",
          scheme: "https:",
          host: target.host,
          port: target.port,
          path_hash: hashEgressPathForLog("/"),
          resolved_ip: target.address,
          decision: "allow",
          status: 200,
          duration_ms: Date.now() - started,
        });
        clientSocket.write("HTTP/1.1 200 Connection Established\r\n\r\n");
        if (preConnectChunks.length > 0) {
          const initialPayload = preConnectChunks.length === 1
            ? preConnectChunks[0]
            : Buffer.concat(preConnectChunks);
          preConnectChunks.length = 0;
          totalBytes += initialPayload.length;
          if (totalBytes > maxTunnelBytes) {
            teardown();
            return;
          }
          upstreamSocket.write(initialPayload);
        }
        const checkTotal = (delta: number) => {
          totalBytes += delta;
          if (totalBytes > maxTunnelBytes) teardown();
        };
        pipeWithByteLimit(upstreamSocket, clientSocket, maxTunnelBytes, checkTotal, teardown);
        pipeWithByteLimit(clientSocket, upstreamSocket, maxTunnelBytes, checkTotal, teardown);
      });

      upstreamSocket.on("error", () => {
        if (tornDown) return;
        tornDown = true;
        cleanupPreConnect();
        clearTimeout(connectTimer);
        clearTimeout(hardLifetimeTimer);
        releaseConn();
        try { upstreamSocket.setTimeout(0); } catch { /* Best effort. */ }
        if (!connected) {
          writeSocketError(clientSocket, 502, "upstream_fetch_failed", "대상 터널 연결에 실패했습니다.");
        } else {
          try { clientSocket.destroy(); } catch { /* Best effort. */ }
        }
      });
      upstreamSocket.on("close", teardown);
      clientSocket.on("error", teardown);
      clientSocket.on("close", teardown);
      if (clientAborted || clientSocket.destroyed) {
        teardown();
      }
    } catch (error) {
      cleanupPreConnect();
      releaseConn();
      const err =
        error instanceof EgressPolicyError
          ? error
          : new EgressPolicyError(403, "private_address_blocked", "CONNECT 대상이 차단되었습니다.");
      emitAudit({
        ts: new Date().toISOString(),
        kind: "connect",
        method: "CONNECT",
        scheme: "https:",
        host: normalizeHost(authority.host),
        port: authority.port,
        path_hash: hashEgressPathForLog("/"),
        resolved_ip: null,
        decision: "deny",
        reason: err.code,
        status: err.status,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, err.status, err.code, err.message);
    }
  };

  // WebSocket Upgrade forwarding via pinned TCP connect (no second DNS lookup).
  const handleUpgradeRequest = async (
    req: IncomingProxyRequest,
    clientSocket: net.Socket,
    head: Buffer,
  ) => {
    const started = Date.now();
    const method = String(req.method ?? "GET").toUpperCase();

    if (!verifyProxyAuth(req, proxyAuthToken)) {
      emitAudit({
        ts: new Date().toISOString(),
        kind: "ws",
        method,
        scheme: "ws:",
        host: "",
        port: 0,
        path_hash: hashEgressPathForLog("/"),
        resolved_ip: null,
        decision: "deny",
        reason: "proxy_auth_required",
        status: 407,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, 407, "proxy_auth_required", "프록시 인증이 필요합니다.");
      return;
    }

    let parsed: URL;
    try {
      const rawUrl = String(req.url ?? "").trim();
      if (/^(?:http|https|ws|wss):\/\//i.test(rawUrl)) {
        parsed = new URL(rawUrl);
      } else {
        const hostHeader = String(req.headers.host ?? "").trim();
        if (!hostHeader) {
          throw new EgressPolicyError(400, "invalid_url", "WebSocket Host 헤더가 없습니다.");
        }
        parsed = new URL(`ws://${hostHeader}${rawUrl.startsWith("/") ? rawUrl : `/${rawUrl}`}`);
      }
      if (
        parsed.protocol !== "ws:" &&
        parsed.protocol !== "wss:" &&
        parsed.protocol !== "http:" &&
        parsed.protocol !== "https:"
      ) {
        throw new EgressPolicyError(403, "invalid_url", "허용되지 않은 WebSocket 스킴입니다.");
      }
      if (parsed.username || parsed.password) {
        throw new EgressPolicyError(403, "invalid_url", "WebSocket URL에 자격증명을 포함할 수 없습니다.");
      }
    } catch (error) {
      const err =
        error instanceof EgressPolicyError
          ? error
          : new EgressPolicyError(400, "invalid_url", "유효하지 않은 WebSocket URL입니다.");
      emitAudit({
        ts: new Date().toISOString(),
        kind: "ws",
        method,
        scheme: "ws:",
        host: "",
        port: 0,
        path_hash: hashEgressPathForLog("/"),
        resolved_ip: null,
        decision: "deny",
        reason: err.code,
        status: err.status,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, err.status, err.code, err.message);
      return;
    }

    const port = parsed.port
      ? Number(parsed.port)
      : parsed.protocol === "wss:" || parsed.protocol === "https:"
        ? 443
        : 80;
    const proto: "ws:" | "wss:" =
      parsed.protocol === "wss:" || parsed.protocol === "https:" ? "wss:" : "ws:";
    const pathHash = hashEgressPathForLog(parsed.pathname || "/");

    if (activeConnections >= maxConnections) {
      emitAudit({
        ts: new Date().toISOString(),
        kind: "ws",
        method,
        scheme: proto,
        host: normalizeHost(parsed.hostname),
        port,
        path_hash: pathHash,
        resolved_ip: null,
        decision: "deny",
        reason: "proxy_busy",
        status: 503,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, 503, "proxy_busy", "프록시 동시 연결 상한에 도달했습니다.");
      return;
    }

    activeConnections += 1;
    let released = false;
    const releaseConn = () => {
      if (released) return;
      released = true;
      activeConnections = Math.max(0, activeConnections - 1);
    };

    let clientAborted = clientSocket.destroyed;
    const preConnectChunks: Buffer[] = head && head.length > 0 ? [head] : [];
    let preConnectBytes = head ? head.length : 0;
    const onPreConnectData = (chunk: Buffer | string) => {
      const buf = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
      preConnectBytes += buf.length;
      if (preConnectBytes > maxTunnelBytes) {
        clientAborted = true;
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
        return;
      }
      preConnectChunks.push(buf);
    };
    const onPreConnectAbort = () => {
      clientAborted = true;
    };
    const cleanupPreConnect = () => {
      clientSocket.removeListener("data", onPreConnectData);
      clientSocket.removeListener("close", onPreConnectAbort);
      clientSocket.removeListener("error", onPreConnectAbort);
    };
    clientSocket.on("data", onPreConnectData);
    clientSocket.once("close", onPreConnectAbort);
    clientSocket.once("error", onPreConnectAbort);

    if (preConnectBytes > maxTunnelBytes || clientAborted) {
      cleanupPreConnect();
      releaseConn();
      try { clientSocket.destroy(); } catch { /* Best effort. */ }
      return;
    }

    try {
      const target = await resolveAndValidateEgressTarget(parsed.hostname, port, {
        ...validationBase,
        protocol: proto,
      });
      if (clientAborted || clientSocket.destroyed) {
        cleanupPreConnect();
        releaseConn();
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
        return;
      }

      const dial = opts.connectOverrideFn?.(target) ?? { host: target.address, port: target.port };
      const upstreamSocket = net.connect({ host: dial.host, port: dial.port });

      let connected = false;
      let tornDown = false;
      let totalBytes = 0;
      const teardown = () => {
        if (tornDown) return;
        tornDown = true;
        cleanupPreConnect();
        clearTimeout(connectTimer);
        clearTimeout(hardLifetimeTimer);
        releaseConn();
        try { upstreamSocket.setTimeout(0); } catch { /* Best effort. */ }
        try { upstreamSocket.destroy(); } catch { /* Best effort. */ }
        try { clientSocket.destroy(); } catch { /* Best effort. */ }
      };

      const connectTimer = setTimeout(() => {
        if (!connected && !tornDown) {
          tornDown = true;
          cleanupPreConnect();
          clearTimeout(hardLifetimeTimer);
          releaseConn();
          try { upstreamSocket.setTimeout(0); } catch { /* Best effort. */ }
          try { upstreamSocket.destroy(); } catch { /* Best effort. */ }
          writeSocketError(clientSocket, 504, "upstream_timeout", "WebSocket 연결 시간이 초과되었습니다.");
        }
      }, requestTimeoutMs);
      const hardLifetimeTimer = setTimeout(teardown, maxTunnelDurationMs);
      upstreamSocket.setTimeout(requestTimeoutMs, teardown);

      upstreamSocket.once("connect", () => {
        if (tornDown || clientAborted || clientSocket.destroyed) {
          teardown();
          return;
        }
        connected = true;
        clearTimeout(connectTimer);
        cleanupPreConnect();
        emitAudit({
          ts: new Date().toISOString(),
          kind: "ws",
          method,
          scheme: proto,
          host: target.host,
          port: target.port,
          path_hash: pathHash,
          resolved_ip: target.address,
          decision: "allow",
          status: 101,
          duration_ms: Date.now() - started,
        });

        const cleanHeaders = stripRequestHeaders(req.headers, true);
        cleanHeaders["host"] = parsed.host;
        const lines: string[] = [`${method} ${parsed.pathname}${parsed.search} HTTP/1.1`];
        for (const [k, v] of Object.entries(cleanHeaders)) {
          if (Array.isArray(v)) {
            for (const item of v) lines.push(`${k}: ${item}`);
          } else {
            lines.push(`${k}: ${v}`);
          }
        }
        lines.push("", "");
        upstreamSocket.write(lines.join("\r\n"));
        if (preConnectChunks.length > 0) {
          const initialPayload = preConnectChunks.length === 1
            ? preConnectChunks[0]
            : Buffer.concat(preConnectChunks);
          preConnectChunks.length = 0;
          totalBytes += initialPayload.length;
          if (totalBytes > maxTunnelBytes) {
            teardown();
            return;
          }
          upstreamSocket.write(initialPayload);
        }
        const checkTotal = (delta: number) => {
          totalBytes += delta;
          if (totalBytes > maxTunnelBytes) teardown();
        };
        pipeWithByteLimit(upstreamSocket, clientSocket, maxTunnelBytes, checkTotal, teardown);
        pipeWithByteLimit(clientSocket, upstreamSocket, maxTunnelBytes, checkTotal, teardown);
      });

      upstreamSocket.on("error", () => {
        if (tornDown) return;
        tornDown = true;
        cleanupPreConnect();
        clearTimeout(connectTimer);
        clearTimeout(hardLifetimeTimer);
        releaseConn();
        try { upstreamSocket.setTimeout(0); } catch { /* Best effort. */ }
        if (!connected) {
          writeSocketError(clientSocket, 502, "upstream_fetch_failed", "WebSocket 업스트림 연결에 실패했습니다.");
        } else {
          try { clientSocket.destroy(); } catch { /* Best effort. */ }
        }
      });
      upstreamSocket.on("close", teardown);
      clientSocket.on("error", teardown);
      clientSocket.on("close", teardown);
      if (clientAborted || clientSocket.destroyed) {
        teardown();
      }
    } catch (error) {
      cleanupPreConnect();
      releaseConn();
      const err =
        error instanceof EgressPolicyError
          ? error
          : new EgressPolicyError(403, "private_address_blocked", "WebSocket 대상이 차단되었습니다.");
      emitAudit({
        ts: new Date().toISOString(),
        kind: "ws",
        method,
        scheme: proto,
        host: normalizeHost(parsed.hostname),
        port,
        path_hash: pathHash,
        resolved_ip: null,
        decision: "deny",
        reason: err.code,
        status: err.status,
        duration_ms: Date.now() - started,
      });
      writeSocketError(clientSocket, err.status, err.code, err.message);
    }
  };

  // Use raw net.createServer so plain HTTP (with deterministic Connection: close FIN),
  // HTTPS CONNECT, and WebSocket Upgrade all operate directly on real net.Sockets
  // across Bun 1.3.x, Bun 1.4.x, and Node.js without node:http keep-alive/upgrade quirks.
  const server = net.createServer((clientSocket) => {
    openSockets.add(clientSocket);
    clientSocket.once("close", () => {
      openSockets.delete(clientSocket);
    });
    clientSocket.on("error", () => {
      /* Handled per-request / cleanup on close. */
    });

    void (async () => {
      const headStarted = Date.now();
      let parsed: { req: IncomingProxyRequest; head: Buffer } | null;
      try {
        parsed = await readRawHttpRequestHead(
          clientSocket,
          headerTimeoutMs,
          maxHeaderBytes,
          maxHeaders,
        );
      } catch (error) {
        const err =
          error instanceof EgressPolicyError
            ? error
            : new EgressPolicyError(400, "invalid_request", "HTTP 요청 형식이 올바르지 않습니다.");
        emitAudit({
          ts: new Date().toISOString(),
          kind: "http",
          method: "INVALID",
          scheme: "http:",
          host: "",
          port: 0,
          path_hash: hashEgressPathForLog("/"),
          resolved_ip: null,
          decision: "deny",
          reason: err.code,
          status: err.status,
          duration_ms: Date.now() - headStarted,
        });
        writeSocketError(
          clientSocket,
          err.status,
          err.code,
          err.message,
          err.status === 408 ? 80 : 200,
        );
        return;
      }
      if (!parsed) {
        try {
          if (!clientSocket.destroyed) clientSocket.destroy();
        } catch {
          /* Best effort. */
        }
        return;
      }
      const { req, head } = parsed;
      if (req.method === "CONNECT") {
        await handleConnectRequest(req, clientSocket, head);
      } else if (isUpgradeRequest(req.headers)) {
        await handleUpgradeRequest(req, clientSocket, head);
      } else {
        await handleHttpRequest(req, clientSocket, head);
      }
    })();
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(listenPort, listenHost, () => {
      server.removeListener("error", reject);
      resolve();
    });
  });

  const addr = server.address();
  const boundPort = typeof addr === "object" && addr ? addr.port : listenPort;
  const boundHost = typeof addr === "object" && addr ? addr.address : listenHost;
  const formattedHost = boundHost.includes(":") ? `[${boundHost}]` : boundHost;

  return {
    server,
    host: boundHost,
    port: boundPort,
    url: `http://${formattedHost}:${boundPort}`,
    close: () =>
      new Promise<void>((resolve) => {
        server.close(() => resolve());
        for (const sock of openSockets) {
          try { sock.destroy(); } catch { /* Best effort. */ }
        }
        openSockets.clear();
      }),
  };
}

function parseCsvEnv(raw: string | undefined): string[] | undefined {
  const list = String(raw ?? "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return list.length > 0 ? list : undefined;
}

function parseIntEnv(raw: string | undefined, fallback: number): number {
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? Math.floor(n) : fallback;
}

if (import.meta.main) {
  const listenHost = (process.env.WEB_EGRESS_PROXY_HOST ?? "127.0.0.1").trim();
  const listenPort = parseIntEnv(process.env.WEB_EGRESS_PROXY_PORT, 18081);

  createWebEgressProxyServer({
    listenHost,
    listenPort,
    allowedOrigins: parseCsvEnv(process.env.WEB_EGRESS_PROXY_ALLOWED_ORIGINS),
    allowedHosts: parseCsvEnv(process.env.WEB_EGRESS_PROXY_ALLOWED_HOSTS),
    allowedMethods: parseCsvEnv(process.env.WEB_EGRESS_PROXY_ALLOWED_METHODS),
    blockedHosts: parseCsvEnv(process.env.WEB_EGRESS_PROXY_BLOCKED_HOSTS),
    blockedIps: parseCsvEnv(process.env.WEB_EGRESS_PROXY_BLOCKED_IPS),
    proxyAuthToken: (process.env.WEB_EGRESS_PROXY_AUTH_TOKEN ?? "").trim() || undefined,
    maxResponseBytes: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_MAX_RESPONSE_BYTES,
      DEFAULT_MAX_RESPONSE_BYTES,
    ),
    maxTunnelBytes: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_MAX_TUNNEL_BYTES,
      DEFAULT_MAX_TUNNEL_BYTES,
    ),
    maxConnections: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_MAX_CONNECTIONS,
      DEFAULT_MAX_CONNECTIONS,
    ),
    requestTimeoutMs: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_TIMEOUT_MS,
      DEFAULT_REQUEST_TIMEOUT_MS,
    ),
    headerTimeoutMs: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_HEADER_TIMEOUT_MS,
      DEFAULT_HEADER_TIMEOUT_MS,
    ),
    maxHeaderBytes: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_MAX_HEADER_BYTES,
      DEFAULT_MAX_REQUEST_HEADER_BYTES,
    ),
    maxHeaders: parseIntEnv(
      process.env.WEB_EGRESS_PROXY_MAX_HEADERS,
      DEFAULT_MAX_REQUEST_HEADERS,
    ),
    onAudit: (ev) => {
      console.error(JSON.stringify({ component: "web_egress_proxy", ...ev }));
    },
  }).then((handle) => {
    console.error(JSON.stringify({ component: "web_egress_proxy", event: "listening", url: handle.url }));
  });
}
