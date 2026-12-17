// Link OG preview + link-safety inspection, extracted verbatim from
// broker.remote-hub.ts (Broker Phase 1A). This subsystem is deliberately
// self-contained: no database, HubBot, peer, or push dependencies — only
// SSRF-hardened outbound http(s) fetches with TTL caches.

import { lookup as dnsLookup } from "node:dns/promises";

// Shared request-validation error. Thrown by this module and by
// broker/telephony.ts; broker.remote-hub.ts matches it via instanceof, so the
// class identity must stay shared through this export.
export class RequestValidationError extends Error {}

// --- Link OG Preview (SSRF-hardened metadata fetcher with TTL cache) ---

type OgPreview = {
  ok: boolean;
  url?: string;
  domain?: string;
  title?: string;
  description?: string;
  image?: string;
  site_name?: string;
};

const OG_CACHE_TTL_MS = 30 * 60_000;
const OG_NEG_CACHE_TTL_MS = 5 * 60_000;
const OG_CACHE_MAX = 200;
const OG_MAX_HTML_BYTES = 256 * 1024;
const OG_TIMEOUT_MS = 4500;
const ogCache = new Map<string, { expiresAt: number; value: OgPreview }>();
const ogInFlight = new Map<string, Promise<OgPreview>>();

function isPrivateIp(ip: string): boolean {
  const lower = ip.trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!lower) return true;
  if (lower === "::1" || lower === "::" || lower.startsWith("fc") || lower.startsWith("fd") || /^fe[89ab]/.test(lower) || lower.startsWith("ff")) {
    return true;
  }
  const v4 = lower.startsWith("::ffff:") ? lower.slice(7) : lower;
  const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(v4);
  if (!m) {
    // Allow standard global unicast IPv6 (2000::/3, e.g., 2001:, 2404:, 2606:, 2a00:); reject all other non-IPv4 addresses.
    if (/^[23][0-9a-f]{0,3}:[0-9a-f:]+$/.test(lower)) return false;
    return true;
  }
  const [a, b] = [Number(m[1]), Number(m[2])];
  if (a === 0 || a === 10 || a === 127) return true;
  if (a === 169 && b === 254) return true;
  if (a === 172 && b >= 16 && b <= 31) return true;
  if (a === 192 && b === 168) return true;
  if (a === 100 && b >= 64 && b <= 127) return true; // CGNAT / Tailscale
  if (a >= 224) return true;
  return false;
}

export async function assertPublicHttpUrl(rawUrl: string): Promise<URL> {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new RequestValidationError("Invalid URL");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new RequestValidationError("Only http and https URLs are allowed");
  }
  if (parsed.username || parsed.password) {
    throw new RequestValidationError("Credentials in URL are not allowed");
  }
  const host = parsed.hostname.toLowerCase();
  if (!host || host === "localhost" || host.endsWith(".local") || host.endsWith(".internal")) {
    throw new RequestValidationError("Private hosts are not allowed");
  }
  if (process.env.CLAUDE_PEERS_ALLOW_PRIVATE_OG === "1") return parsed;
  if (/^[\d.]+$/.test(host) || host.includes(":")) {
    if (isPrivateIp(host.replace(/^\[|\]$/g, ""))) throw new RequestValidationError("Private IP not allowed");
    return parsed;
  }
  const addrs = await dnsLookup(host, { all: true }).catch(() => []);
  if (!addrs.length || addrs.some((entry) => isPrivateIp(entry.address))) {
    throw new RequestValidationError("Host resolved to private or unknown address");
  }
  return parsed;
}

type LinkSafetyRisk = "safe" | "caution" | "danger";
type LinkSafetySeverity = "caution" | "danger";
interface LinkSafetyReason {
  code: string;
  severity: LinkSafetySeverity;
  ko: string;
  en: string;
}

const LINK_SAFETY_REASON_TEXT: Record<string, { ko: string; en: string }> = {
  unsafe_scheme: { ko: "http/https가 아닌 위험한 URL 스킴입니다.", en: "The URL uses an unsafe non-HTTP(S) scheme." },
  embedded_credentials: { ko: "URL에 사용자명/비밀번호가 포함되어 있습니다.", en: "The URL embeds a username or password." },
  private_host: { ko: "사설망·루프백·내부 호스트를 가리킵니다.", en: "The host is private, loopback, internal, or link-local." },
  punycode_domain: { ko: "유사 문자 도메인 가능성이 있는 퓨니코드 도메인입니다.", en: "The hostname uses punycode/IDN encoding." },
  label_mismatch: { ko: "표시 텍스트의 주소와 실제 링크 주소가 다릅니다.", en: "The visible label hostname differs from the actual URL hostname." },
  insecure_http: { ko: "암호화되지 않은 HTTP 링크입니다.", en: "The link uses unencrypted HTTP." },
  raw_ip_host: { ko: "도메인 대신 원시 IP 주소를 사용합니다.", en: "The URL uses a raw IP address instead of a hostname." },
  url_shortener: { ko: "최종 목적지가 숨겨지는 단축 URL 서비스입니다.", en: "The URL uses a known link-shortening service." },
  executable_download: { ko: "실행 파일·설치 파일을 바로 내려받을 수 있는 링크입니다.", en: "The link appears to download an executable or installer." },
  unsafe_redirect: { ko: "리다이렉트 대상이 비공개 주소이거나 안전하지 않습니다.", en: "A redirect target is private or unsafe." },
  invalid_url: { ko: "URL 형식이 올바르지 않습니다.", en: "The URL is malformed." },
};

function makeLinkSafetyReason(code: string, severity: LinkSafetySeverity): LinkSafetyReason {
  const text = LINK_SAFETY_REASON_TEXT[code] ?? { ko: "추가 확인이 필요한 링크입니다.", en: "This link needs additional review." };
  return { code, severity, ko: text.ko, en: text.en };
}

function addLinkReason(map: Map<string, LinkSafetyReason>, code: string, severity: LinkSafetySeverity): void {
  const existing = map.get(code);
  if (!existing || (existing.severity !== "danger" && severity === "danger")) {
    map.set(code, makeLinkSafetyReason(code, severity));
  }
}

const URL_SHORTENER_HOSTS = new Set([
  "bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "cutt.ly",
  "rb.gy", "rebrand.ly", "han.gl", "me2.do", "vo.la", "shorturl.at", "s.id",
]);
const EXECUTABLE_EXTENSIONS = [".apk", ".exe", ".msi", ".dmg", ".pkg", ".sh", ".bat", ".cmd", ".ps1", ".scr", ".vbs", ".jar"];
const EXECUTABLE_CONTENT_TYPES = new Set([
  "application/vnd.android.package-archive",
  "application/x-msdownload",
  "application/x-dosexec",
  "application/x-sh",
]);

function hostLooksLikeIpLiteral(host: string): boolean {
  return /^[\d.]+$/.test(host) || host.includes(":");
}

function collectStaticLinkSafetyReasons(rawUrl: string, label = ""): {
  parsed: URL | null;
  reasons: Map<string, LinkSafetyReason>;
} {
  const reasons = new Map<string, LinkSafetyReason>();
  let parsed: URL | null = null;
  try {
    parsed = new URL(rawUrl);
  } catch {
    addLinkReason(reasons, "invalid_url", "danger");
    addLinkReason(reasons, "unsafe_scheme", "danger");
    return { parsed: null, reasons };
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    addLinkReason(reasons, "unsafe_scheme", "danger");
    return { parsed, reasons };
  }
  if (parsed.username || parsed.password) {
    addLinkReason(reasons, "embedded_credentials", "danger");
  }
  const host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
  const ipLiteral = hostLooksLikeIpLiteral(host);
  const privateHost = !host || host === "localhost" || host.endsWith(".localhost") || host.endsWith(".local") || host.endsWith(".internal") ||
    (ipLiteral && isPrivateIp(host));
  if (privateHost) addLinkReason(reasons, "private_host", "danger");
  if (host.split(".").some((part) => part.startsWith("xn--"))) {
    addLinkReason(reasons, "punycode_domain", "caution");
  }
  const cleanLabel = label.trim();
  if (cleanLabel && host) {
    try {
      const labelUrl = new URL(cleanLabel);
      if ((labelUrl.protocol === "http:" || labelUrl.protocol === "https:") &&
          labelUrl.hostname.toLowerCase().replace(/\.+$/, "") !== host) {
        addLinkReason(reasons, "label_mismatch", "danger");
      }
    } catch { /* Non-URL labels are ordinary text and do not mismatch. */ }
  }
  if (parsed.protocol === "http:") addLinkReason(reasons, "insecure_http", "caution");
  if (ipLiteral && !privateHost) addLinkReason(reasons, "raw_ip_host", "caution");
  for (const shortener of URL_SHORTENER_HOSTS) {
    if (host === shortener || host.endsWith(`.${shortener}`)) {
      addLinkReason(reasons, "url_shortener", "caution");
      break;
    }
  }
  const pathLower = parsed.pathname.toLowerCase();
  if (EXECUTABLE_EXTENSIONS.some((ext) => pathLower.endsWith(ext))) {
    addLinkReason(reasons, "executable_download", "danger");
  }
  return { parsed, reasons };
}

function mergeLinkReasons(target: Map<string, LinkSafetyReason>, source: Map<string, LinkSafetyReason>): void {
  for (const reason of source.values()) addLinkReason(target, reason.code, reason.severity);
}

function hasBlockingStaticLinkReason(reasons: Map<string, LinkSafetyReason>): boolean {
  return Boolean(reasons.get("unsafe_scheme") || reasons.get("embedded_credentials") || reasons.get("private_host"));
}

async function assertLinkSafetyPublicUrl(rawUrl: string): Promise<URL> {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new RequestValidationError("Invalid URL");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new RequestValidationError("Only http and https URLs are allowed");
  }
  if (parsed.username || parsed.password) {
    throw new RequestValidationError("Credentials in URL are not allowed");
  }
  const host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
  if (!host || host === "localhost" || host.endsWith(".localhost") || host.endsWith(".local") || host.endsWith(".internal")) {
    throw new RequestValidationError("Private hosts are not allowed");
  }
  if (/^[\d.]+$/.test(host) || host.includes(":")) {
    if (isPrivateIp(host)) throw new RequestValidationError("Private IP not allowed");
    await assertPublicHttpUrl(rawUrl);
    return parsed;
  }
  const addrs = await dnsLookup(host, { all: true }).catch(() => []);
  if (!addrs.length) throw new RequestValidationError("Host resolved to unknown address");
  if (addrs.some((entry) => isPrivateIp(entry.address))) {
    throw new RequestValidationError("Host resolved to private address");
  }
  await assertPublicHttpUrl(rawUrl);
  return parsed;
}

function classifyPublicUrlAssertionError(error: unknown): "private" | "invalid" | "unknown" {
  const msg = error instanceof Error ? error.message : String(error);
  if (/private|loopback|internal/i.test(msg)) return "private";
  if (/invalid url|only http|credentials/i.test(msg)) return "invalid";
  return "unknown";
}

function isTimeoutFetchError(error: unknown): boolean {
  const err = error as { name?: string; message?: string } | null;
  return /timeout|abort/i.test(err?.name ?? "") || /timed?\s*out|timeout/i.test(err?.message ?? "");
}

export async function inspectLinkSafety(rawUrl: string, label = ""): Promise<Record<string, unknown>> {
  const initial = collectStaticLinkSafetyReasons(rawUrl, label);
  const reasons = new Map(initial.reasons);
  const parsed = initial.parsed;
  const originalHost = parsed?.hostname.toLowerCase() ?? "";
  const scheme = parsed ? parsed.protocol.replace(/:$/, "") : "";
  let finalUrl = parsed ? parsed.toString() : rawUrl;
  let redirectCount = 0;
  let httpStatus: number | null = null;
  let contentType: string | null = null;
  let probeStatus = "not_probed";

  if (parsed && !hasBlockingStaticLinkReason(reasons)) {
    let current = parsed.toString();
    while (true) {
      try {
        await assertLinkSafetyPublicUrl(current);
      } catch (error) {
        const kind = classifyPublicUrlAssertionError(error);
        if (kind === "private") {
          addLinkReason(reasons, redirectCount > 0 ? "unsafe_redirect" : "private_host", "danger");
        } else if (kind === "unknown") {
          probeStatus = "unreachable";
        }
        break;
      }
      let resp: Response;
      try {
        resp = await fetch(current, {
          method: "HEAD",
          redirect: "manual",
          signal: AbortSignal.timeout(3000),
          headers: { "User-Agent": "peers-bridge-link-safety/1.0", "Accept": "*/*" },
        });
        probeStatus = "ok";
        httpStatus = resp.status;
        contentType = resp.headers.get("content-type");
        finalUrl = current;
      } catch (error) {
        probeStatus = isTimeoutFetchError(error) ? "timeout" : "unreachable";
        break;
      }
      const isRedirect = [301, 302, 303, 307, 308].includes(resp.status);
      const location = resp.headers.get("location");
      if (!isRedirect || !location) break;
      if (redirectCount >= 3) break;
      let nextUrl = "";
      try {
        nextUrl = new URL(location, current).toString();
      } catch {
        addLinkReason(reasons, "unsafe_redirect", "danger");
        break;
      }
      const nextStatic = collectStaticLinkSafetyReasons(nextUrl);
      if (hasBlockingStaticLinkReason(nextStatic.reasons)) {
        addLinkReason(reasons, "unsafe_redirect", "danger");
        finalUrl = nextUrl;
        break;
      }
      current = nextUrl;
      redirectCount += 1;
      finalUrl = current;
    }
  }

  const finalStatic = collectStaticLinkSafetyReasons(finalUrl);
  mergeLinkReasons(reasons, finalStatic.reasons);
  const contentTypeMain = (contentType ?? "").split(";")[0].trim().toLowerCase();
  if (contentTypeMain && EXECUTABLE_CONTENT_TYPES.has(contentTypeMain)) {
    addLinkReason(reasons, "executable_download", "danger");
  }

  const reasonList = Array.from(reasons.values());
  const risk: LinkSafetyRisk = reasonList.some((r) => r.severity === "danger")
    ? "danger"
    : (reasonList.length ? "caution" : "safe");
  let finalHost = "";
  try {
    finalHost = new URL(finalUrl).hostname.toLowerCase();
  } catch { /* Keep empty for malformed URLs. */ }
  return {
    ok: true,
    url: rawUrl,
    final_url: finalUrl,
    host: originalHost,
    final_host: finalHost,
    scheme,
    risk,
    reasons: reasonList,
    redirect_count: redirectCount,
    http_status: httpStatus,
    content_type: contentType,
    probe_status: probeStatus,
    checked_at: new Date().toISOString(),
  };
}

function decodeHtmlEntities(input: string): string {
  return input
    .replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos|nbsp);/g, (_, entity: string) => {
      if (entity === "amp") return "&";
      if (entity === "lt") return "<";
      if (entity === "gt") return ">";
      if (entity === "quot") return '"';
      if (entity === "apos") return "'";
      if (entity === "nbsp") return " ";
      if (entity.startsWith("#x") || entity.startsWith("#X")) {
        const cp = parseInt(entity.slice(2), 16);
        return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
      }
      if (entity.startsWith("#")) {
        const cp = parseInt(entity.slice(1), 10);
        return Number.isFinite(cp) && cp > 0 && cp <= 0x10ffff ? String.fromCodePoint(cp) : "";
      }
      return "";
    })
    .replace(/\s+/g, " ")
    .trim();
}

function parseOgFromHtml(html: string, finalUrl: URL): OgPreview {
  const meta = new Map<string, string>();
  const metaRe = /<meta\b[^>]*>/gi;
  let tagMatch: RegExpExecArray | null;
  while ((tagMatch = metaRe.exec(html)) !== null) {
    const tag = tagMatch[0];
    let key = "";
    let content = "";
    const attrRe = /([a-zA-Z0-9_:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/g;
    let attr: RegExpExecArray | null;
    while ((attr = attrRe.exec(tag)) !== null) {
      const name = attr[1].toLowerCase();
      const val = attr[2] ?? attr[3] ?? attr[4] ?? "";
      if ((name === "property" || name === "name") && !key) key = val.toLowerCase().trim();
      else if (name === "content") content = val;
    }
    if (key && content && !meta.has(key)) meta.set(key, decodeHtmlEntities(content));
  }
  const titleMatch = /<title\b[^>]*>([\s\S]*?)<\/title>/i.exec(html);
  const fallbackTitle = titleMatch ? decodeHtmlEntities(titleMatch[1]) : "";
  const title = (meta.get("og:title") || meta.get("twitter:title") || fallbackTitle).slice(0, 180);
  const description = (meta.get("og:description") || meta.get("twitter:description") || meta.get("description") || "").slice(0, 260);
  const siteName = (meta.get("og:site_name") || "").slice(0, 80);
  let image = "";
  const rawImage = meta.get("og:image") || meta.get("og:image:secure_url") || meta.get("twitter:image") || "";
  if (rawImage) {
    try {
      const resolved = new URL(rawImage, finalUrl);
      if (resolved.protocol === "https:" || resolved.protocol === "http:") image = resolved.toString();
    } catch { /* Ignore invalid image URL. */ }
  }
  const hasOg = Boolean(meta.has("og:title") || meta.has("og:description") || meta.has("og:image") || meta.has("twitter:title") || meta.has("twitter:image"));
  if (!hasOg && !title) return { ok: false };
  return {
    ok: true,
    url: finalUrl.toString(),
    domain: finalUrl.hostname.replace(/^www\./i, ""),
    title,
    description,
    image,
    site_name: siteName,
  };
}

export async function fetchOgPreview(rawUrl: string): Promise<OgPreview> {
  let current = await assertPublicHttpUrl(rawUrl);
  const cacheKey = current.toString();
  const cached = ogCache.get(cacheKey);
  if (cached && cached.expiresAt > Date.now()) return cached.value;
  const pending = ogInFlight.get(cacheKey);
  if (pending) return pending;

  const task = (async (): Promise<OgPreview> => {
    try {
      let resp: Response | null = null;
      for (let hop = 0; hop < 4; hop++) {
        resp = await fetch(current.toString(), {
          method: "GET",
          redirect: "manual",
          signal: AbortSignal.timeout(OG_TIMEOUT_MS),
          headers: {
            "User-Agent": "Mozilla/5.0 (compatible; peers-bridge-og/1.0)",
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
            "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
          },
        });
        if (resp.status >= 300 && resp.status < 400) {
          const loc = resp.headers.get("location");
          if (!loc) return { ok: false };
          current = await assertPublicHttpUrl(new URL(loc, current).toString());
          continue;
        }
        break;
      }
      if (!resp || !resp.ok) return { ok: false };
      const ctype = (resp.headers.get("content-type") ?? "").toLowerCase();
      if (!ctype.includes("text/html") && !ctype.includes("application/xhtml+xml")) return { ok: false };
      const reader = resp.body?.getReader();
      if (!reader) return { ok: false };
      const chunks: Uint8Array[] = [];
      let total = 0;
      const decoder = new TextDecoder("utf-8", { fatal: false });
      let html = "";
      while (total < OG_MAX_HTML_BYTES) {
        const { done, value } = await reader.read();
        if (done) break;
        if (value) {
          chunks.push(value);
          total += value.byteLength;
          html += decoder.decode(value, { stream: true });
          if (/<\/head>/i.test(html)) break;
        }
      }
      try { await reader.cancel(); } catch { /* Best effort. */ }
      html += decoder.decode();
      return parseOgFromHtml(html, current);
    } catch {
      return { ok: false };
    }
  })();

  ogInFlight.set(cacheKey, task);
  try {
    const value = await task;
    if (ogCache.size >= OG_CACHE_MAX) {
      const oldestKey = ogCache.keys().next().value;
      if (oldestKey) ogCache.delete(oldestKey);
    }
    ogCache.set(cacheKey, { expiresAt: Date.now() + (value.ok ? OG_CACHE_TTL_MS : OG_NEG_CACHE_TTL_MS), value });
    return value;
  } finally {
    ogInFlight.delete(cacheKey);
  }
}
