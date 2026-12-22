/**
 * HubBot web-fetch: SSRF-hardened page retrieval with a Firecrawl v2 primary
 * and a DNS-pinned direct HTTP(S) fallback. Errors never echo the raw URL,
 * secrets, or internal IP addresses.
 */

import http from "node:http";
import https from "node:https";
import { createGunzip, createInflate, type Transform } from "node:zlib";
import { detectSecretOrPii } from "../hubbot_manual";
import { RequestValidationError, resolvePublicHttpTarget } from "./link_preview";

export class WebFetchError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "WebFetchError";
    this.status = status;
    this.code = code;
  }
}

const ERROR_CODES = [
  "invalid_url",
  "private_address_blocked",
  "url_contains_secret_or_pii",
  "unsupported_content_type",
  "unsupported_content_encoding",
  "empty_content",
  "response_too_large",
  "too_many_redirects",
  "upstream_http_error",
  "upstream_timeout",
  "upstream_fetch_failed",
] as const;

/** Known `WebFetchError.code` values (array + property access both work). */
export const WEB_FETCH_ERROR_CODES = Object.freeze(
  Object.assign([...ERROR_CODES], Object.fromEntries(ERROR_CODES.map((code) => [code, code]))) as unknown as
    typeof ERROR_CODES & Record<(typeof ERROR_CODES)[number], (typeof ERROR_CODES)[number]>,
);

export interface WebFetchInput {
  url: string;
  max_chars?: number;
  offset?: number;
}

export interface WebFetchDeps {
  firecrawlApiKey?: string;
  getRuntimeSecrets: () => string[];
  redactFn: (text: string, extra?: string[]) => string;
  resolveTargetFn?: (
    rawUrl: string,
    opts: { allowPrivate?: boolean; allowedPorts?: number[] },
  ) => Promise<PublicTarget>;
  /** Total time budget in milliseconds (defaults to TOTAL_DEADLINE_MS). */
  deadlineMs?: number;
}

export interface WebFetchResult {
  ok: true;
  url: string;
  final_url: string;
  title: string;
  content: string;
  provider: "firecrawl" | "direct";
  content_type: string;
  offset: number;
  total_chars: number;
  has_more: boolean;
  next_offset: number;
}

const MAX_URL_LENGTH = 2048;
const DEFAULT_MAX_CHARS = 2400;
const MIN_MAX_CHARS = 200;
const MAX_MAX_CHARS = 2800;
const MAX_BODY_BYTES = 512 * 1024;
const MAX_REDIRECTS = 5;
const TOTAL_DEADLINE_MS = 17_000;

export type PublicTarget = { url: URL; address: string; family: 4 | 6 };

function cpLength(text: string): number {
  return Array.from(text).length;
}

function cpSlice(text: string, max: number): string {
  return Array.from(text).slice(0, max).join("");
}

function isValidCodePoint(cp: number): boolean {
  if (!Number.isFinite(cp)) return false;
  if (cp === 0 || cp > 0x10ffff) return false;
  if (cp >= 0xd800 && cp <= 0xdfff) return false;
  return true;
}

function decodeHtmlEntitiesSafe(input: string): string {
  if (!input.includes("&")) return input;
  let out = "";
  let index = 0;
  while (index < input.length) {
    const amp = input.indexOf("&", index);
    if (amp < 0) {
      out += input.slice(index);
      break;
    }
    out += input.slice(index, amp);
    const semi = input.indexOf(";", amp + 1);
    if (semi < 0 || semi - amp > 14) {
      out += "&";
      index = amp + 1;
      continue;
    }
    const entity = input.slice(amp + 1, semi);
    let decoded: string | null = null;
    if (entity === "amp") decoded = "&";
    else if (entity === "lt") decoded = "<";
    else if (entity === "gt") decoded = ">";
    else if (entity === "quot") decoded = '"';
    else if (entity === "apos" || entity === "#39") decoded = "'";
    else if (entity === "nbsp") decoded = " ";
    else if (/^#x[0-9a-f]+$/i.test(entity)) {
      const cp = parseInt(entity.slice(2), 16);
      if (Number.isFinite(cp) && isValidCodePoint(cp)) {
        decoded = String.fromCodePoint(cp);
      } else {
        decoded = "\uFFFD";
      }
    } else if (/^#\d+$/.test(entity)) {
      const cp = parseInt(entity.slice(1), 10);
      if (Number.isFinite(cp) && isValidCodePoint(cp)) {
        decoded = String.fromCodePoint(cp);
      } else {
        decoded = "\uFFFD";
      }
    }
    if (decoded === null) {
      out += `&${entity};`;
    } else {
      out += decoded;
    }
    index = semi + 1;
  }
  return out;
}

function isForbiddenInvisible(cp: number, allowNewlineTab: boolean): boolean {
  if (allowNewlineTab && (cp === 0x0a || cp === 0x09)) return false;
  if (cp <= 0x1f || (cp >= 0x7f && cp <= 0x9f)) return true;
  if (cp === 0x2028 || cp === 0x2029) return true;
  if (cp >= 0x202a && cp <= 0x202e) return true;
  if (cp >= 0x2066 && cp <= 0x2069) return true;
  if (cp === 0x200e || cp === 0x200f || cp === 0x061c) return true;
  if (cp >= 0x200b && cp <= 0x200d) return true;
  if (cp === 0xfeff) return true;
  if (cp >= 0xe0000 && cp <= 0xe007f) return true;
  return false;
}

function stripInvisible(text: string, allowNewlineTab: boolean): string {
  let out = "";
  for (const ch of text) {
    const cp = ch.codePointAt(0) ?? 0;
    if (isForbiddenInvisible(cp, allowNewlineTab)) {
      if ((cp === 0x2028 || cp === 0x2029) && allowNewlineTab) out += "\n";
      continue;
    }
    out += ch;
  }
  return out;
}

function normalizeExtractedText(text: string): string {
  return text
    .replace(/\r\n?/g, "\n")
    .replace(/\u00a0/g, " ")
    .replace(/[ \t]+/g, " ")
    .replace(/ *\n */g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function extractHtmlTitle(rawHtml: string): string {
  let title = "";
  try {
    new HTMLRewriter()
      .on("title", {
        text(chunk: { text: string }) {
          title += chunk.text;
        },
      })
      .transform(rawHtml);
  } catch {
    return "";
  }
  return stripInvisible(decodeHtmlEntitiesSafe(title), false)
    .replace(/[\r\n]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** Linear-time HTML → readable text/markdown extraction via Bun HTMLRewriter. */
function extractHtmlText(rawHtml: string, finalUrl: string): { title: string; content: string } {
  const title = extractHtmlTitle(rawHtml);
  let sanitized = rawHtml;
  try {
    sanitized = new HTMLRewriter()
      .on("script, style, noscript, svg, template, head, title, iframe, object, embed", {
        element(el: { remove: () => void }) {
          el.remove();
        },
      })
      .transform(rawHtml) as unknown as string;
  } catch {
    sanitized = rawHtml;
  }
  const parts: string[] = [];
  const pushText = (text: string) => {
    if (!text) return;
    const cleaned = stripInvisible(decodeHtmlEntitiesSafe(text), true);
    if (cleaned) parts.push(cleaned);
  };
  try {
    new HTMLRewriter()
      .on("*", {
        text(chunk: { text: string }) {
          pushText(chunk.text);
        },
      })
      .on("h1, h2, h3, h4, h5, h6", {
        element(el: { tagName: string; onEndTag: (cb: () => void) => void }) {
          const level = Number(el.tagName.slice(1)) || 1;
          parts.push(`\n\n${"#".repeat(Math.max(1, Math.min(6, level)))} `);
          el.onEndTag(() => parts.push("\n\n"));
        },
      })
      .on("p, div, section, article, header, footer, main, aside, nav, blockquote, ul, ol, table, tr, pre", {
        element(el: { onEndTag: (cb: () => void) => void }) {
          parts.push("\n\n");
          el.onEndTag(() => parts.push("\n\n"));
        },
      })
      .on("li", {
        element(el: { onEndTag: (cb: () => void) => void }) {
          parts.push("\n- ");
          el.onEndTag(() => parts.push("\n"));
        },
      })
      .on("br", {
        element() {
          parts.push("\n");
        },
      })
      .on("hr", {
        element() {
          parts.push("\n\n---\n\n");
        },
      })
      .on("a", {
        element(el: { getAttribute: (name: string) => string | null; onEndTag: (cb: () => void) => void }) {
          const href = el.getAttribute("href");
          let absolute = "";
          if (href && href.trim()) {
            try {
              const resolved = new URL(href.trim(), finalUrl);
              if (resolved.protocol === "http:" || resolved.protocol === "https:") {
                absolute = resolved.toString();
              }
            } catch {
              absolute = "";
            }
          }
          parts.push("[");
          el.onEndTag(() => parts.push(absolute ? `](${absolute})` : "]"));
        },
      })
      .transform(sanitized);
  } catch {
    /* Fall through with whatever linear extraction collected. */
  }
  const content = normalizeExtractedText(parts.join(""));
  return { title, content };
}

function isAllowedContentType(contentTypeHeader: string): boolean {
  const mime = contentTypeHeader.split(";")[0].trim().toLowerCase();
  if (!mime) return true;
  if (mime.startsWith("text/")) return true;
  return (
    mime === "application/json" ||
    mime === "application/xml" ||
    mime === "application/xhtml+xml"
  );
}

function parseCharset(contentTypeHeader: string): string | null {
  const match = /charset\s*=\s*["']?([^;"'\s]+)/i.exec(contentTypeHeader);
  return match ? match[1].trim().toLowerCase() : null;
}

function sniffMetaCharset(bytes: Uint8Array): string | null {
  const head = Buffer.from(bytes.subarray(0, Math.min(bytes.length, 2048))).toString("latin1");
  const metaCharset = /<meta[^>]+charset\s*=\s*["']?\s*([a-z0-9._:-]+)/i.exec(head);
  if (metaCharset) return metaCharset[1].trim().toLowerCase();
  const metaHttp = /<meta[^>]+content\s*=\s*["'][^"']*charset\s*=\s*([a-z0-9._:-]+)/i.exec(head);
  return metaHttp ? metaHttp[1].trim().toLowerCase() : null;
}

function decodeWithCharset(bytes: Uint8Array, charset: string | null): string {
  const label = charset || "utf-8";
  try {
    return new TextDecoder(label, { fatal: false }).decode(bytes);
  } catch {
    try {
      return new TextDecoder("utf-8", { fatal: false }).decode(bytes);
    } catch {
      return Buffer.from(bytes).toString("utf-8");
    }
  }
}

/** Bun 1.4.4-compatible DNS-pinned lookup handler (supports callback and `all`). */
export function createPinnedLookup(address: string, family: 4 | 6) {
  return (_host: string, opts: any, cb: any) => {
    if (typeof opts === "function") {
      opts(null, address, family);
    } else if (opts && opts.all) {
      cb(null, [{ address, family }]);
    } else {
      cb(null, address, family);
    }
  };
}

function mapValidationError(error: unknown): never {
  if (error instanceof WebFetchError) throw error;
  const message = error instanceof Error ? error.message : String(error);
  if (/private|unknown address|Private hosts/i.test(message)) {
    throw new WebFetchError(422, "private_address_blocked", "비공개 또는 내부 주소로의 요청을 거부했습니다.");
  }
  throw new WebFetchError(422, "invalid_url", "요청 URL이 올바르지 않습니다.");
}

function decodePercentRuns(rawUrl: string): string {
  // Decode each valid percent-run independently so one malformed/non-UTF-8
  // sequence (e.g. `%ff` or a trailing `%`) cannot disable detection for the
  // rest of the URL (fail-open bug).
  return rawUrl.replace(/(?:%[0-9a-f]{2})+/gi, (run) => {
    const bytes = run.match(/[0-9a-f]{2}/gi)!.map((h) => parseInt(h, 16));
    return new TextDecoder("utf-8", { fatal: false }).decode(Uint8Array.from(bytes));
  });
}

function assertNoUrlExfiltration(
  rawUrl: string,
  deps: WebFetchDeps,
): void {
  // WHATWG `new URL()` strips embedded ASCII tab/CR/LF characters, so a secret
  // split by those control characters bypasses a raw-string scan yet is still
  // sent intact (canonicalized) on the wire. Scan both the raw input and the
  // canonical href, each in raw and percent-decoded form.
  const candidates = [rawUrl];
  try {
    const canonical = new URL(rawUrl).href;
    if (canonical !== rawUrl) candidates.push(canonical);
  } catch {
    // resolver will reject invalid URLs
  }
  const secrets = deps.getRuntimeSecrets();
  for (const candidate of candidates) {
    if (
      detectSecretOrPii(candidate, secrets, deps.redactFn) !== null ||
      detectSecretOrPii(decodePercentRuns(candidate), secrets, deps.redactFn) !== null
    ) {
      throw new WebFetchError(
        422,
        "url_contains_secret_or_pii",
        "URL에 비밀값 또는 개인정보가 포함되어 요청을 거부했습니다.",
      );
    }
  }
}

function isRedirectStatus(status: number): boolean {
  return status === 301 || status === 302 || status === 303 || status === 307 || status === 308;
}

async function readBounded(
  stream: AsyncIterable<Uint8Array>,
  onLimit: () => void,
): Promise<Buffer> {
  const chunks: Buffer[] = [];
  let total = 0;
  let exceeded = false;
  try {
    for await (const chunk of stream) {
      const buf = Buffer.from(chunk);
      const remaining = MAX_BODY_BYTES - total;
      if (buf.length >= remaining) {
        if (remaining > 0) chunks.push(buf.subarray(0, remaining));
        total = MAX_BODY_BYTES;
        exceeded = true;
        onLimit();
        break;
      }
      chunks.push(buf);
      total += buf.length;
    }
  } catch (error) {
    if (!exceeded) throw error;
  }
  return Buffer.concat(chunks);
}

interface DirectFetchResult {
  finalUrl: string;
  status: number;
  headers: http.IncomingHttpHeaders;
  body: Buffer;
}

export async function resolvePublicHttpTargetWithDeadline(
  rawUrl: string,
  opts: { allowPrivate?: boolean; allowedPorts?: number[] },
  deadlineMs: number,
  resolveFn: (
    rawUrl: string,
    opts: { allowPrivate?: boolean; allowedPorts?: number[] },
  ) => Promise<PublicTarget> = resolvePublicHttpTarget,
): Promise<PublicTarget> {
  const remaining = deadlineMs - Date.now();
  if (remaining <= 0) {
    throw new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
  }
  const lookupPromise = Promise.resolve().then(() => resolveFn(rawUrl, opts));
  // Swallow any late rejection if the deadline wins the race so it can never
  // surface as an unhandled promise rejection.
  lookupPromise.catch(() => {});
  let timer: ReturnType<typeof setTimeout> | null = null;
  try {
    return await Promise.race([
      lookupPromise,
      new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => {
          reject(new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다."));
        }, Math.max(1, remaining));
      }),
    ]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function directFetchWithPinnedDns(
  initialTarget: PublicTarget,
  deadlineMs: number,
  allowPrivate: boolean,
  allowedPorts: number[] | undefined,
  deps: WebFetchDeps,
): Promise<DirectFetchResult> {
  let current = initialTarget;
  let redirects = 0;
  const resolveTargetFn = deps.resolveTargetFn ?? resolvePublicHttpTarget;

  while (true) {
    const remaining = deadlineMs - Date.now();
    if (remaining <= 0) {
      throw new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
    }
    const result = await new Promise<DirectFetchResult>((resolve, reject) => {
      const isHttps = current.url.protocol === "https:";
      const mod = isHttps ? https : http;
      const hostname = current.url.hostname.replace(/^\[|\]$/g, "");
      const port = current.url.port ? Number(current.url.port) : (isHttps ? 443 : 80);
      const options: http.RequestOptions = {
        method: "GET",
        hostname,
        port,
        path: current.url.pathname + current.url.search,
        headers: {
          "User-Agent": "OpenHubBot-WebFetch/1.0",
          "Accept": "text/markdown, text/plain, text/html;q=0.9",
          "Accept-Encoding": "identity",
        },
        lookup: createPinnedLookup(current.address, current.family) as any,
        ...(isHttps ? { servername: hostname } : {}),
      };

      let settled = false;
      let timer: ReturnType<typeof setTimeout> | null = null;
      const done = (fn: () => void) => {
        if (settled) return;
        settled = true;
        if (timer) clearTimeout(timer);
        fn();
      };
      let req: http.ClientRequest;
      timer = setTimeout(() => {
        try { req?.destroy(); } catch { /* Best effort. */ }
        done(() => reject(new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.")));
      }, Math.max(1, remaining));

      try {
        req = mod.request(options, (res) => {
          const status = res.statusCode ?? 0;
          const headers = res.headers;
          if (isRedirectStatus(status)) {
            res.resume();
            done(() => resolve({ finalUrl: current.url.toString(), status, headers, body: Buffer.alloc(0) }));
            return;
          }
          if (status < 200 || status >= 300) {
            res.resume();
            done(() => reject(new WebFetchError(502, "upstream_http_error", "대상 서버가 오류를 반환했습니다.")));
            return;
          }
          const contentTypeHeader = String(headers["content-type"] ?? "");
          if (!isAllowedContentType(contentTypeHeader)) {
            res.destroy();
            done(() => reject(new WebFetchError(422, "unsupported_content_type", "지원하지 않는 응답 형식입니다.")));
            return;
          }
          const encoding = String(headers["content-encoding"] ?? "").trim().toLowerCase();
          let stream: AsyncIterable<Uint8Array> = res;
          let decoder: Transform | null = null;
          if (!encoding || encoding === "identity") {
            stream = res;
          } else if (encoding === "gzip" || encoding === "x-gzip") {
            decoder = createGunzip();
            res.pipe(decoder);
            stream = decoder;
          } else if (encoding === "deflate") {
            decoder = createInflate();
            res.pipe(decoder);
            stream = decoder;
          } else {
            res.destroy();
            done(() => reject(new WebFetchError(422, "unsupported_content_encoding", "지원하지 않는 응답 인코딩입니다.")));
            return;
          }
          readBounded(stream, () => {
            try { decoder?.destroy(); } catch { /* Best effort. */ }
            try { res.destroy(); } catch { /* Best effort. */ }
          }).then(
            (body) => done(() => resolve({ finalUrl: current.url.toString(), status, headers, body })),
            (error) => {
              if (error instanceof WebFetchError) {
                done(() => reject(error));
              } else if (decoder) {
                done(() => reject(new WebFetchError(422, "unsupported_content_encoding", "응답 압축을 해제할 수 없습니다.")));
              } else {
                done(() => reject(new WebFetchError(502, "upstream_fetch_failed", "대상 페이지를 가져오지 못했습니다.")));
              }
            },
          );
        });
      } catch {
        done(() => reject(new WebFetchError(502, "upstream_fetch_failed", "대상 페이지를 가져오지 못했습니다.")));
        return;
      }
      req.on("error", (error: NodeJS.ErrnoException) => {
        if (error?.code === "ETIMEDOUT" || /timeout|timed out/i.test(error?.message ?? "")) {
          done(() => reject(new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.")));
        } else {
          done(() => reject(new WebFetchError(502, "upstream_fetch_failed", "대상 페이지를 가져오지 못했습니다.")));
        }
      });
      req.end();
    });

    if (isRedirectStatus(result.status)) {
      const location = result.headers.location;
      if (!location) {
        throw new WebFetchError(502, "upstream_http_error", "리다이렉트 대상이 없습니다.");
      }
      if (redirects >= MAX_REDIRECTS) {
        throw new WebFetchError(502, "too_many_redirects", "리다이렉트가 너무 많습니다.");
      }
      const rawLocation = String(location);
      assertNoUrlExfiltration(rawLocation, deps);
      let nextUrl: string;
      try {
        nextUrl = new URL(rawLocation, current.url).toString();
      } catch {
        throw new WebFetchError(422, "invalid_url", "리다이렉트 URL이 올바르지 않습니다.");
      }
      assertNoUrlExfiltration(nextUrl, deps);
      try {
        current = await resolvePublicHttpTargetWithDeadline(
          nextUrl,
          { allowPrivate, allowedPorts },
          deadlineMs,
          resolveTargetFn,
        );
      } catch (error) {
        mapValidationError(error);
      }
      redirects += 1;
      continue;
    }
    return result;
  }
}

interface FirecrawlOutcome {
  markdown: string;
  title: string;
  finalUrl: string;
}

async function fetchViaFirecrawl(
  target: PublicTarget,
  apiKey: string,
  timeoutMs: number,
): Promise<FirecrawlOutcome> {
  const endpoint =
    (process.env.CLAUDE_PEERS_FIRECRAWL_SCRAPE_URL ?? "").trim() ||
    "https://api.firecrawl.dev/v2/scrape";
  let resp: Response;
  try {
    resp = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Authorization": `Bearer ${apiKey}`,
        "Content-Type": "application/json",
        "Accept": "application/json",
      },
      body: JSON.stringify({
        url: target.url.toString(),
        formats: ["markdown"],
        onlyMainContent: true,
      }),
      signal: AbortSignal.timeout(Math.max(1, timeoutMs)),
    });
  } catch (error) {
    if (isAbortError(error)) {
      throw new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
    }
    throw new WebFetchError(502, "upstream_fetch_failed", "웹 페이지를 가져오지 못했습니다.");
  }
  if (resp.status !== 200 && !resp.ok) {
    throw mapFirecrawlStatusError(resp.status);
  }
  let payload: any = null;
  try {
    payload = await resp.json();
  } catch {
    payload = null;
  }
  const data = payload && typeof payload === "object" ? (payload as any).data : null;
  const markdown = data && typeof data.markdown === "string" ? data.markdown : "";
  const metadata = data && data.metadata && typeof data.metadata === "object" ? data.metadata : {};
  const title = typeof metadata.title === "string" ? metadata.title : "";
  const finalUrl =
    typeof metadata.sourceURL === "string" && metadata.sourceURL.trim()
      ? metadata.sourceURL
      : target.url.toString();
  return { markdown, title, finalUrl };
}

function isAbortError(error: unknown): boolean {
  const err = error as { name?: string; message?: string } | null;
  return /abort|timeout/i.test(err?.name ?? "") || /timed? out|timeout|aborted/i.test(err?.message ?? "");
}

function mapFirecrawlStatusError(status: number): WebFetchError {
  if (status === 408 || status === 504) {
    return new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
  }
  return new WebFetchError(502, "upstream_http_error", "웹 페이지 제공자가 오류를 반환했습니다.");
}

export async function fetchWebPage(
  input: WebFetchInput,
  deps: WebFetchDeps,
): Promise<WebFetchResult> {
  const deadlineMs = Date.now() + (deps.deadlineMs ?? TOTAL_DEADLINE_MS);
  const rawUrl = typeof input?.url === "string" ? input.url.trim() : "";
  if (!rawUrl || rawUrl.length > MAX_URL_LENGTH) {
    throw new WebFetchError(422, "invalid_url", "요청 URL이 올바르지 않습니다.");
  }
  const rawMaxChars = typeof input.max_chars === "number" && Number.isFinite(input.max_chars)
    ? Math.floor(input.max_chars)
    : DEFAULT_MAX_CHARS;
  const maxChars = Math.max(MIN_MAX_CHARS, Math.min(MAX_MAX_CHARS, rawMaxChars));
  const rawOffset = typeof input.offset === "number" && Number.isFinite(input.offset)
    ? Math.floor(input.offset)
    : 0;
  const offset = Math.max(0, rawOffset);

  assertNoUrlExfiltration(rawUrl, deps);

  const allowPrivate = process.env.CLAUDE_PEERS_ALLOW_PRIVATE_WEB_FETCH === "1";
  const allowedPorts = allowPrivate ? undefined : [80, 443];
  const resolveTargetFn = deps.resolveTargetFn ?? resolvePublicHttpTarget;
  let target: PublicTarget;
  try {
    target = await resolvePublicHttpTargetWithDeadline(
      rawUrl,
      { allowPrivate, allowedPorts },
      deadlineMs,
      resolveTargetFn,
    );
  } catch (error) {
    mapValidationError(error);
  }

  let fullContent = "";
  let title = "";
  let finalUrl = target.url.toString();
  let provider: "firecrawl" | "direct" = "direct";
  let contentType = "text/html";

  const firecrawlApiKey = (deps?.firecrawlApiKey ?? "").trim();
  let firecrawlAttempted = false;
  let firecrawlError: WebFetchError | null = null;
  if (firecrawlApiKey) {
    firecrawlAttempted = true;
    const remaining = deadlineMs - Date.now();
    if (remaining > 0) {
      try {
        const outcome = await fetchViaFirecrawl(
          target,
          firecrawlApiKey,
          Math.min(10_000, remaining),
        );
        if (outcome.markdown.trim()) {
          fullContent = normalizeExtractedText(stripInvisible(outcome.markdown, true));
          title = stripInvisible(outcome.title, false).replace(/[\r\n]+/g, " ").trim();
          finalUrl = outcome.finalUrl;
          provider = "firecrawl";
          contentType = "text/markdown";
        }
      } catch (error) {
        firecrawlError =
          error instanceof WebFetchError
            ? error
            : new WebFetchError(502, "upstream_fetch_failed", "웹 페이지를 가져오지 못했습니다.");
      }
    }
  }

  if (!fullContent) {
    const remaining = deadlineMs - Date.now();
    if (firecrawlAttempted && remaining <= 1500) {
      if (firecrawlError) throw firecrawlError;
      throw new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
    }
    if (remaining <= 0) {
      throw new WebFetchError(504, "upstream_timeout", "요청 시간이 초과되었습니다.");
    }
    const direct = await directFetchWithPinnedDns(target, deadlineMs, allowPrivate, allowedPorts, deps);
    finalUrl = direct.finalUrl;
    const headerContentType = String(direct.headers["content-type"] ?? "");
    const mime = headerContentType.split(";")[0].trim().toLowerCase();
    contentType = mime || "text/plain";
    const isHtml = contentType === "text/html" || contentType === "application/xhtml+xml";
    let charset = parseCharset(headerContentType);
    if (!charset && isHtml) charset = sniffMetaCharset(direct.body);
    const decoded = decodeWithCharset(direct.body, charset);
    if (isHtml) {
      const extracted = extractHtmlText(decoded, finalUrl);
      title = extracted.title || title;
      fullContent = extracted.content;
    } else {
      fullContent = normalizeExtractedText(stripInvisible(decoded, true));
    }
    provider = "direct";
  }

  if (!fullContent.trim()) {
    throw new WebFetchError(
      422,
      "empty_content",
      "페이지 본문이 비어 있습니다(JS 렌더링 전용 페이지일 수 있음).",
    );
  }

  // Rust serde_json rejects lone UTF-16 surrogates. Repair any unpaired
  // surrogates in all returned string fields (direct and Firecrawl paths).
  title = title.toWellFormed();
  fullContent = fullContent.toWellFormed();
  finalUrl = finalUrl.toWellFormed();

  const chars = Array.from(fullContent);
  const totalChars = chars.length;
  const safeOffset = Math.min(offset, totalChars);
  const slice = chars.slice(safeOffset, safeOffset + maxChars).join("");
  const nextOffset = safeOffset + Array.from(slice).length;
  const hasMore = nextOffset < totalChars;

  return {
    ok: true,
    url: input.url,
    final_url: finalUrl,
    title,
    content: slice,
    provider,
    content_type: contentType,
    offset: safeOffset,
    total_chars: totalChars,
    has_more: hasMore,
    next_offset: nextOffset,
  };
}
