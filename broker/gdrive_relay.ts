/**
 * Optional Google Drive Relay lane (PR 1.5 — zero-hub-storage file delivery).
 *
 * Security & architecture:
 * - Opt-in via `enable_relay: true` on OAuth start, requiring the actual
 *   granted `https://www.googleapis.com/auth/drive.file` scope from Google.
 * - Every relay route returns `403 relay_scope_not_enabled` when disconnected
 *   from relay scope.
 * - All relay files live inside a single dedicated Drive folder
 *   (`openhubbot-relay` by default, tagged `appProperties.openhubbot_relay = "1"`,
 *   or an operator-selected single folder via `PATCH /config`).
 * - Every download and delete verifies server-side that the target file is
 *   non-trashed, NOT a folder or shortcut, and directly inside `relay_folder_id`
 *   (fail closed with `403 relay_file_forbidden`).
 * - Zero hub storage: uploads stream via Google Drive resumable upload with
 *   strict origin pinning (`redirect: "error"`) and an in-flight byte cap
 *   (`GOOGLE_DRIVE_RELAY_MAX_BYTES`, default 25 MB, clamped [1 MB, 100 MB]);
 *   downloads stream `response.body` directly to the client.
 * - Never creates public / `anyone with link` permissions.
 * - Peer tokens remain blocked (same operator + hub-internal boundary as PR 1;
 *   peer-token room-scoped relay is reserved for a separate explicit review).
 */

import type { Database } from "bun:sqlite";

// --- Constants ---------------------------------------------------------------

export const GDRIVE_DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file";
export const GDRIVE_RELAY_ENV_MAX_BYTES = "GOOGLE_DRIVE_RELAY_MAX_BYTES";
export const GDRIVE_RELAY_DEFAULT_MAX_BYTES = 25 * 1024 * 1024;
export const GDRIVE_RELAY_MIN_MAX_BYTES = 1 * 1024 * 1024;
export const GDRIVE_RELAY_MAX_MAX_BYTES = 100 * 1024 * 1024;

export const GDRIVE_RELAY_DEFAULT_FOLDER_NAME = "openhubbot-relay";
export const GDRIVE_RELAY_APP_PROP_KEY = "openhubbot_relay";
export const GDRIVE_RELAY_ROOM_PROP_KEY = "openhubbot_room_id";
export const GDRIVE_RELAY_TASK_PROP_KEY = "openhubbot_task_id";

export const GDRIVE_FOLDER_MIME = "application/vnd.google-apps.folder";
export const GDRIVE_SHORTCUT_MIME = "application/vnd.google-apps.shortcut";
export const GDRIVE_RELAY_UPLOAD_TIMEOUT_MS = 120_000;
export const GDRIVE_RELAY_MAX_PAGE_SIZE = 50;

const RELAY_TAG_RE = /^[A-Za-z0-9_.:-]{1,100}$/;
const MIME_TYPE_RE = /^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}\/[a-z0-9][a-z0-9!#$&^_.+-]{0,127}$/;
const RELAY_FILE_FIELDS = "id,name,mimeType,size,createdTime,modifiedTime,webViewLink,parents,trashed,appProperties";

// Active content types forced to octet-stream on relay download even with attachment + nosniff.
const UNSAFE_INLINE_MIMES = new Set([
  "text/html",
  "application/xhtml+xml",
  "image/svg+xml",
  "text/xml",
  "application/xml",
  "text/javascript",
  "application/javascript",
  "application/x-javascript",
  "text/ecmascript",
  "application/ecmascript",
  "text/xsl",
  "application/xslt+xml",
]);

// --- Types -------------------------------------------------------------------

export interface RelayConnectionInfo {
  hub_id: string;
  scope: string;
  relay_enabled: number;
  relay_folder_id: string | null;
  relay_folder_name: string | null;
}

export interface RelayDriveFileMeta {
  id: string;
  name: string;
  mimeType: string;
  size: number | null;
  createdTime: string | null;
  modifiedTime: string | null;
  webViewLink: string | null;
  parents: string[];
  trashed: boolean;
  appProperties: Record<string, string>;
}

export class GdriveRelayHttpError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message = code) {
    super(message);
    this.name = "GdriveRelayHttpError";
    this.status = status;
    this.code = code;
  }
}

export interface GdriveRelayDeps {
  db: Database;
  hubId: string;
  env: Record<string, string | undefined>;
  pinnedApiOrigin: string;
  nowIso: () => string;
  getConnection: () => RelayConnectionInfo | null;
  getAccessToken: () => Promise<string>;
  clearAccessTokenCache: () => void;
  pinnedFetch: (
    rawUrl: string,
    allowedOrigin: string,
    init: RequestInit,
    timeoutMs?: number,
  ) => Promise<Response>;
  assertPinnedUrl: (rawUrl: string, allowedOrigin: string) => URL;
  readBoundedBytes: (res: Response, maxBytes: number) => Promise<Buffer>;
  fetchDriveJson: (pathWithQuery: string, accessToken: string, maxBytes?: number) => Promise<Record<string, unknown>>;
  validateDriveId: (raw: unknown) => string | null;
  escapeDriveQueryLiteral: (raw: string) => string;
  httpTimeoutMs?: number;
}

// --- Pure helpers ------------------------------------------------------------

export function hasGoogleOAuthScope(scopeStr: string, target: string): boolean {
  if (!scopeStr || !target) return false;
  return scopeStr.split(/\s+/).some((tok) => tok === target);
}

export function isRelayScopeEnabled(conn: RelayConnectionInfo | null | undefined): boolean {
  return Boolean(conn && conn.relay_enabled === 1 && hasGoogleOAuthScope(conn.scope, GDRIVE_DRIVE_FILE_SCOPE));
}

export function resolveRelayMaxBytes(env: Record<string, string | undefined>): number {
  const raw = (env[GDRIVE_RELAY_ENV_MAX_BYTES] ?? "").trim();
  if (!raw || !/^\d+$/.test(raw)) return GDRIVE_RELAY_DEFAULT_MAX_BYTES;
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isFinite(parsed) || parsed <= 0) return GDRIVE_RELAY_DEFAULT_MAX_BYTES;
  return Math.max(GDRIVE_RELAY_MIN_MAX_BYTES, Math.min(GDRIVE_RELAY_MAX_MAX_BYTES, parsed));
}

export function sanitizeRelayFileName(raw: string | null | undefined): string {
  if (typeof raw !== "string") return "upload.bin";
  let s = raw.replace(/[\x00-\x1f\x7f]/g, "");
  // Keep only the basename across both POSIX and Windows separators.
  const parts = s.split(/[\\/]/);
  s = parts[parts.length - 1] ?? "";
  s = s.replace(/["';]/g, "_").trim();
  if (!s || s === "." || s === ".." || /^\.+$/.test(s)) return "upload.bin";
  const codePoints = Array.from(s);
  if (codePoints.length > 180) {
    s = codePoints.slice(0, 180).join("").trim();
  }
  return s || "upload.bin";
}

export function buildAttachmentContentDisposition(fileName: string): string {
  const safe = sanitizeRelayFileName(fileName);
  const asciiRaw = safe
    .replace(/[^\x20-\x7e]/g, "_")
    .replace(/["\\;]/g, "_")
    .trim();
  const ascii = asciiRaw && !/^_+$/.test(asciiRaw) ? asciiRaw : "download.bin";
  const utf8Encoded = encodeURIComponent(safe).replace(
    /['()*]/g,
    (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase()}`,
  );
  return `attachment; filename="${ascii}"; filename*=UTF-8''${utf8Encoded}`;
}

export function validateRelayTag(raw: string | null | undefined): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  return RELAY_TAG_RE.test(trimmed) ? trimmed : null;
}

function parseUploadContentType(rawHeader: string | null): { mimeType: string } | { error: string } {
  const raw = (rawHeader ?? "").trim();
  if (!raw) return { mimeType: "application/octet-stream" };
  const base = raw.split(";")[0]?.trim().toLowerCase() ?? "";
  if (!base) return { mimeType: "application/octet-stream" };
  if (/[\x00-\x1f\x7f]/.test(base) || !MIME_TYPE_RE.test(base)) {
    return { error: "Invalid Content-Type header" };
  }
  if (base.startsWith("application/vnd.google-apps.")) {
    return { error: "Google native MIME types are not allowed for relay uploads" };
  }
  return { mimeType: base };
}

function safeDownloadContentType(rawMime: string): string {
  const base = rawMime.split(";")[0]?.trim().toLowerCase() ?? "";
  if (!base || !MIME_TYPE_RE.test(base)) return "application/octet-stream";
  if (UNSAFE_INLINE_MIMES.has(base)) return "application/octet-stream";
  return base;
}

function jsonNoStore(body: Record<string, unknown>, status = 200): Response {
  const res = Response.json(body, { status });
  res.headers.set("Cache-Control", "no-store");
  return res;
}

function normalizeAppProperties(raw: unknown): Record<string, string> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
    if (typeof value === "string") out[key] = value;
  }
  return out;
}

function normalizeRelayFileMeta(raw: Record<string, unknown>): RelayDriveFileMeta | null {
  const id = typeof raw.id === "string" ? raw.id : "";
  if (!id) return null;
  const sizeRaw = raw.size;
  const sizeNum = typeof sizeRaw === "string"
    ? Number.parseInt(sizeRaw, 10)
    : typeof sizeRaw === "number"
      ? sizeRaw
      : NaN;
  const parents = Array.isArray(raw.parents)
    ? raw.parents.filter((p): p is string => typeof p === "string")
    : [];
  return {
    id,
    name: typeof raw.name === "string" ? raw.name : "",
    mimeType: typeof raw.mimeType === "string" ? raw.mimeType : "application/octet-stream",
    size: Number.isFinite(sizeNum) && sizeNum >= 0 ? sizeNum : null,
    createdTime: typeof raw.createdTime === "string" ? raw.createdTime : null,
    modifiedTime: typeof raw.modifiedTime === "string" ? raw.modifiedTime : null,
    webViewLink: typeof raw.webViewLink === "string" ? raw.webViewLink : null,
    parents,
    trashed: raw.trashed === true,
    appProperties: normalizeAppProperties(raw.appProperties),
  };
}

function toRelayRef(meta: RelayDriveFileMeta, fallbackSize?: number, fallbackCreatedAt?: string): Record<string, unknown> {
  return {
    provider: "gdrive-relay",
    file_id: meta.id,
    name: meta.name,
    mime_type: meta.mimeType,
    size: meta.size ?? (typeof fallbackSize === "number" ? fallbackSize : null),
    web_view_link: meta.webViewLink,
    created_at: meta.createdTime ?? meta.modifiedTime ?? fallbackCreatedAt ?? null,
    room_id: meta.appProperties[GDRIVE_RELAY_ROOM_PROP_KEY] ?? null,
    task_id: meta.appProperties[GDRIVE_RELAY_TASK_PROP_KEY] ?? null,
  };
}

function isContainedRelayFile(meta: RelayDriveFileMeta, relayFolderId: string): boolean {
  if (meta.trashed) return false;
  if (meta.mimeType === GDRIVE_FOLDER_MIME) return false;
  if (meta.mimeType === GDRIVE_SHORTCUT_MIME) return false;
  return meta.parents.includes(relayFolderId);
}

// --- Module ------------------------------------------------------------------

export function createGdriveRelayModule(deps: GdriveRelayDeps) {
  const { db, hubId, pinnedApiOrigin } = deps;
  const maxBytes = resolveRelayMaxBytes(deps.env);
  const httpTimeoutMs = deps.httpTimeoutMs ?? 15_000;

  let ensureFolderInFlight: Promise<{ id: string; name: string }> | null = null;

  function requireRelayConnection(): RelayConnectionInfo {
    const conn = deps.getConnection();
    if (!conn) {
      throw new GdriveRelayHttpError(409, "gdrive_not_connected", "Google Drive is not connected");
    }
    if (!isRelayScopeEnabled(conn)) {
      throw new GdriveRelayHttpError(
        403,
        "relay_scope_not_enabled",
        "Google Drive relay scope (drive.file) is not enabled. Reconnect with enable_relay: true.",
      );
    }
    return conn;
  }

  async function fetchRelayMeta(fileId: string, accessToken: string): Promise<RelayDriveFileMeta> {
    const raw = await deps.fetchDriveJson(
      `/drive/v3/files/${encodeURIComponent(fileId)}?fields=${encodeURIComponent(RELAY_FILE_FIELDS)}`,
      accessToken,
      64 * 1024,
    );
    const meta = normalizeRelayFileMeta(raw);
    if (!meta) {
      throw new GdriveRelayHttpError(502, "gdrive_api_error", "Invalid Drive file metadata");
    }
    return meta;
  }

  async function assertContainedFile(
    fileId: string,
    relayFolderId: string | null,
    accessToken: string,
  ): Promise<RelayDriveFileMeta> {
    if (!relayFolderId || !deps.validateDriveId(relayFolderId)) {
      throw new GdriveRelayHttpError(403, "relay_file_forbidden", "Target file is outside the dedicated relay folder");
    }
    const meta = await fetchRelayMeta(fileId, accessToken);
    if (!isContainedRelayFile(meta, relayFolderId)) {
      throw new GdriveRelayHttpError(403, "relay_file_forbidden", "Target file is outside the dedicated relay folder");
    }
    return meta;
  }

  async function postDriveJson(
    pathWithQuery: string,
    accessToken: string,
    body: Record<string, unknown>,
  ): Promise<Record<string, unknown>> {
    const res = await deps.pinnedFetch(
      `${pinnedApiOrigin}${pathWithQuery}`,
      pinnedApiOrigin,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${accessToken}`,
          "Content-Type": "application/json; charset=UTF-8",
          Accept: "application/json",
        },
        body: JSON.stringify(body),
      },
      httpTimeoutMs,
    );
    if (res.status === 401) {
      deps.clearAccessTokenCache();
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (!res.ok) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(502, "gdrive_api_error", `Google Drive API returned HTTP ${res.status}`);
    }
    const raw = await deps.readBoundedBytes(res, 64 * 1024);
    try {
      return JSON.parse(raw.toString("utf8")) as Record<string, unknown>;
    } catch {
      throw new GdriveRelayHttpError(502, "gdrive_api_error", "Google Drive API returned invalid JSON");
    }
  }

  function commitRelayFolderCas(candidateId: string, candidateName: string): { id: string; name: string } {
    const folderName = candidateName || GDRIVE_RELAY_DEFAULT_FOLDER_NAME;
    const res = db.run(
      `UPDATE gdrive_connections
       SET relay_folder_id = ?, relay_folder_name = ?, updated_at = ?
       WHERE hub_id = ? AND relay_folder_id IS NULL`,
      [candidateId, folderName, deps.nowIso(), hubId],
    );
    if (res.changes > 0) {
      return { id: candidateId, name: folderName };
    }
    const latest = deps.getConnection();
    if (!latest) {
      throw new GdriveRelayHttpError(409, "gdrive_not_connected", "Google Drive is not connected");
    }
    if (!isRelayScopeEnabled(latest)) {
      throw new GdriveRelayHttpError(
        403,
        "relay_scope_not_enabled",
        "Google Drive relay scope (drive.file) is not enabled. Reconnect with enable_relay: true.",
      );
    }
    if (latest.relay_folder_id && deps.validateDriveId(latest.relay_folder_id)) {
      return {
        id: latest.relay_folder_id,
        name: latest.relay_folder_name || GDRIVE_RELAY_DEFAULT_FOLDER_NAME,
      };
    }
    throw new GdriveRelayHttpError(409, "relay_folder_conflict", "Relay folder state changed concurrently");
  }

  async function ensureRelayFolderImpl(accessToken: string): Promise<{ id: string; name: string }> {
    const conn = requireRelayConnection();
    const existingId = conn.relay_folder_id;
    if (existingId && deps.validateDriveId(existingId)) {
      return { id: existingId, name: conn.relay_folder_name || GDRIVE_RELAY_DEFAULT_FOLDER_NAME };
    }

    // Look up an already-created relay folder tagged with appProperties before creating a new one.
    const q = `mimeType = '${GDRIVE_FOLDER_MIME}' and trashed = false and appProperties has { key='${GDRIVE_RELAY_APP_PROP_KEY}' and value='1' }`;
    const params = new URLSearchParams({
      q,
      fields: "files(id,name,mimeType,trashed)",
      pageSize: "5",
      orderBy: "createdTime asc",
    });
    const found = await deps.fetchDriveJson(`/drive/v3/files?${params.toString()}`, accessToken, 64 * 1024);
    const candidates = Array.isArray(found.files) ? found.files : [];
    for (const item of candidates) {
      if (!item || typeof item !== "object") continue;
      const meta = normalizeRelayFileMeta(item as Record<string, unknown>);
      if (meta && !meta.trashed && meta.mimeType === GDRIVE_FOLDER_MIME && deps.validateDriveId(meta.id)) {
        return commitRelayFolderCas(meta.id, meta.name);
      }
    }

    const createdRaw = await postDriveJson(
      `/drive/v3/files?fields=${encodeURIComponent("id,name,mimeType,trashed,webViewLink")}`,
      accessToken,
      {
        name: GDRIVE_RELAY_DEFAULT_FOLDER_NAME,
        mimeType: GDRIVE_FOLDER_MIME,
        appProperties: { [GDRIVE_RELAY_APP_PROP_KEY]: "1" },
      },
    );
    const created = normalizeRelayFileMeta(createdRaw);
    if (!created || !deps.validateDriveId(created.id)) {
      throw new GdriveRelayHttpError(502, "relay_folder_create_failed", "Failed to create Google Drive relay folder");
    }
    return commitRelayFolderCas(created.id, created.name);
  }

  async function ensureRelayFolder(accessToken: string): Promise<{ id: string; name: string }> {
    if (!ensureFolderInFlight) {
      const p = ensureRelayFolderImpl(accessToken).finally(() => {
        if (ensureFolderInFlight === p) ensureFolderInFlight = null;
      });
      ensureFolderInFlight = p;
    }
    return ensureFolderInFlight;
  }

  async function handleUpload(req: Request, url: URL): Promise<Response> {
    requireRelayConnection();

    const parsedType = parseUploadContentType(req.headers.get("Content-Type"));
    if ("error" in parsedType) {
      try { await req.body?.cancel(); } catch { /* best effort */ }
      return jsonNoStore({ error: "invalid_content_type", message: parsedType.error }, 400);
    }

    const contentLengthHeader = (req.headers.get("Content-Length") ?? "").trim();
    if (!contentLengthHeader || !/^\d+$/.test(contentLengthHeader)) {
      try { await req.body?.cancel(); } catch { /* best effort */ }
      return jsonNoStore(
        { error: "length_required", message: "A valid non-negative Content-Length header is required for relay uploads" },
        411,
      );
    }
    const declaredLength = Number.parseInt(contentLengthHeader, 10);
    if (!Number.isSafeInteger(declaredLength) || declaredLength < 0) {
      try { await req.body?.cancel(); } catch { /* best effort */ }
      return jsonNoStore(
        { error: "length_required", message: "A valid non-negative Content-Length header is required for relay uploads" },
        411,
      );
    }
    if (declaredLength > maxBytes) {
      try { await req.body?.cancel(); } catch { /* best effort */ }
      return jsonNoStore(
        { error: "file_too_large", message: `Relay upload exceeds max allowed size (${maxBytes} bytes)` },
        413,
      );
    }

    const rawRoomId = (url.searchParams.get("room_id") ?? req.headers.get("X-Gdrive-Room-Id") ?? "").trim();
    const rawTaskId = (url.searchParams.get("task_id") ?? req.headers.get("X-Gdrive-Task-Id") ?? "").trim();
    let roomId: string | null = null;
    let taskId: string | null = null;
    if (rawRoomId) {
      roomId = validateRelayTag(rawRoomId);
      if (!roomId) {
        try { await req.body?.cancel(); } catch { /* best effort */ }
        return jsonNoStore({ error: "invalid_room_id", message: "Invalid room_id format" }, 400);
      }
    }
    if (rawTaskId) {
      taskId = validateRelayTag(rawTaskId);
      if (!taskId) {
        try { await req.body?.cancel(); } catch { /* best effort */ }
        return jsonNoStore({ error: "invalid_task_id", message: "Invalid task_id format" }, 400);
      }
    }

    let rawName = url.searchParams.get("name");
    if (!rawName) {
      const headerName = req.headers.get("X-Gdrive-File-Name");
      if (headerName) {
        try {
          rawName = headerName.includes("%") ? decodeURIComponent(headerName) : headerName;
        } catch {
          rawName = headerName;
        }
      }
    }
    const fileName = sanitizeRelayFileName(rawName);

    const accessToken = await deps.getAccessToken();
    const folder = await ensureRelayFolder(accessToken);

    const appProperties: Record<string, string> = {
      [GDRIVE_RELAY_APP_PROP_KEY]: "1",
    };
    if (roomId) appProperties[GDRIVE_RELAY_ROOM_PROP_KEY] = roomId;
    if (taskId) appProperties[GDRIVE_RELAY_TASK_PROP_KEY] = taskId;

    // 1. Initiate Google Drive resumable upload session.
    const initHeaders: Record<string, string> = {
      Authorization: `Bearer ${accessToken}`,
      "Content-Type": "application/json; charset=UTF-8",
      "X-Upload-Content-Type": parsedType.mimeType,
      "X-Upload-Content-Length": String(declaredLength),
      Accept: "application/json",
    };

    const initRes = await deps.pinnedFetch(
      `${pinnedApiOrigin}/upload/drive/v3/files?uploadType=resumable&fields=${encodeURIComponent(RELAY_FILE_FIELDS)}`,
      pinnedApiOrigin,
      {
        method: "POST",
        headers: initHeaders,
        body: JSON.stringify({
          name: fileName,
          mimeType: parsedType.mimeType,
          parents: [folder.id],
          appProperties,
        }),
      },
      httpTimeoutMs,
    );
    if (initRes.status === 401) {
      deps.clearAccessTokenCache();
      try { await initRes.body?.cancel(); } catch { /* best effort */ }
      try { await req.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (!initRes.ok) {
      try { await initRes.body?.cancel(); } catch { /* best effort */ }
      try { await req.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(502, "relay_upload_init_failed", `Google Drive returned HTTP ${initRes.status}`);
    }

    const locationHeader = (initRes.headers.get("location") ?? "").trim();
    try { await initRes.body?.cancel(); } catch { /* best effort */ }
    if (!locationHeader) {
      try { await req.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(502, "relay_upload_init_failed", "Resumable upload Location header missing");
    }

    let uploadUrl: URL;
    try {
      uploadUrl = deps.assertPinnedUrl(locationHeader, pinnedApiOrigin);
    } catch {
      try { await req.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(502, "upstream_host_blocked", "Blocked non-pinned resumable upload Location");
    }

    // 2. Stream incoming bytes straight into the pinned resumable session URL.
    let sessionCancelled = false;
    const cancelResumableSession = async (): Promise<void> => {
      if (sessionCancelled) return;
      sessionCancelled = true;
      try {
        const cancelRes = await fetch(uploadUrl.toString(), {
          method: "DELETE",
          redirect: "error",
          signal: AbortSignal.timeout(3_000),
        });
        try { await cancelRes.body?.cancel(); } catch { /* best effort */ }
      } catch { /* best effort */ }
    };

    let uploadedBytes = 0;
    let exceeded = false;
    let lengthMismatch = false;
    const abortController = new AbortController();
    const timer = setTimeout(() => abortController.abort(), GDRIVE_RELAY_UPLOAD_TIMEOUT_MS);

    const putHeaders: Record<string, string> = {
      "Content-Type": parsedType.mimeType,
      "Content-Length": String(declaredLength),
      Accept: "application/json",
    };

    const uploadBody: BodyInit = req.body
      ? req.body.pipeThrough(
          new TransformStream<Uint8Array, Uint8Array>({
            transform(chunk, controller) {
              if (!chunk || chunk.length === 0) return;
              uploadedBytes += chunk.length;
              if (uploadedBytes > maxBytes) {
                exceeded = true;
                abortController.abort();
                controller.error(new Error("relay_file_too_large"));
                return;
              }
              if (uploadedBytes > declaredLength) {
                lengthMismatch = true;
                abortController.abort();
                controller.error(new Error("relay_content_length_mismatch"));
                return;
              }
              controller.enqueue(chunk);
            },
          }),
        )
      : new Uint8Array(0);

    let putRes: Response;
    try {
      putRes = await fetch(uploadUrl.toString(), {
        method: "PUT",
        headers: putHeaders,
        body: uploadBody,
        redirect: "error",
        signal: abortController.signal,
      });
      if (putRes.status >= 300 && putRes.status < 400) {
        try { await putRes.body?.cancel(); } catch { /* best effort */ }
        await cancelResumableSession();
        throw new GdriveRelayHttpError(502, "upstream_redirect_blocked", "Unexpected redirect during resumable upload");
      }
    } catch (error) {
      await cancelResumableSession();
      if (exceeded) {
        throw new GdriveRelayHttpError(
          413,
          "file_too_large",
          `Relay upload exceeds max allowed size (${maxBytes} bytes)`,
        );
      }
      if (lengthMismatch || (error && typeof error === "object" && (error as { code?: string }).code === "ERR_HTTP_CONTENT_LENGTH_MISMATCH")) {
        throw new GdriveRelayHttpError(
          400,
          "content_length_mismatch",
          "Uploaded body length does not match Content-Length header",
        );
      }
      if (error instanceof GdriveRelayHttpError) throw error;
      if (error instanceof Error && error.name === "AbortError") {
        throw new GdriveRelayHttpError(504, "upstream_timeout", "Google Drive relay upload timed out");
      }
      if (error instanceof Error && /redirect/i.test(error.message)) {
        throw new GdriveRelayHttpError(502, "upstream_redirect_blocked", "Unexpected redirect during resumable upload");
      }
      throw new GdriveRelayHttpError(502, "relay_upload_failed", "Failed to stream upload to Google Drive");
    } finally {
      clearTimeout(timer);
    }

    if (putRes.status === 401) {
      deps.clearAccessTokenCache();
      try { await putRes.body?.cancel(); } catch { /* best effort */ }
      await cancelResumableSession();
      throw new GdriveRelayHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (!putRes.ok) {
      try { await putRes.body?.cancel(); } catch { /* best effort */ }
      await cancelResumableSession();
      throw new GdriveRelayHttpError(502, "relay_upload_failed", `Google Drive upload returned HTTP ${putRes.status}`);
    }

    const metaBuf = await deps.readBoundedBytes(putRes, 64 * 1024);
    let metaRaw: Record<string, unknown>;
    try {
      metaRaw = JSON.parse(metaBuf.toString("utf8")) as Record<string, unknown>;
    } catch {
      throw new GdriveRelayHttpError(502, "relay_upload_failed", "Google Drive returned invalid upload metadata");
    }
    const meta = normalizeRelayFileMeta(metaRaw);
    if (!meta) {
      throw new GdriveRelayHttpError(502, "relay_upload_failed", "Google Drive omitted uploaded file ID");
    }

    return jsonNoStore(
      {
        ok: true,
        relay_ref: toRelayRef(
          {
            ...meta,
            appProperties: {
              ...appProperties,
              ...meta.appProperties,
            },
          },
          uploadedBytes,
          deps.nowIso(),
        ),
      },
      201,
    );
  }

  async function handleListFiles(url: URL): Promise<Response> {
    const conn = requireRelayConnection();

    const roomIdRaw = (url.searchParams.get("room_id") ?? "").trim();
    let roomId: string | null = null;
    if (roomIdRaw) {
      roomId = validateRelayTag(roomIdRaw);
      if (!roomId) {
        return jsonNoStore({ error: "invalid_room_id", message: "Invalid room_id format" }, 400);
      }
    }

    const pageSizeRaw = Number.parseInt(url.searchParams.get("page_size") ?? "25", 10);
    const pageSize = Number.isInteger(pageSizeRaw)
      ? Math.max(1, Math.min(GDRIVE_RELAY_MAX_PAGE_SIZE, pageSizeRaw))
      : 25;
    const pageToken = (url.searchParams.get("page_token") ?? "").trim();
    if (pageToken.length > 1024) {
      return jsonNoStore({ error: "invalid_page_token", message: "page_token exceeds max length (1024)" }, 400);
    }

    if (!conn.relay_folder_id || !deps.validateDriveId(conn.relay_folder_id)) {
      return jsonNoStore({
        ok: true,
        relay_folder_id: null,
        relay_folder_name: null,
        files: [],
        next_page_token: null,
      });
    }

    const relayFolderId = conn.relay_folder_id;
    const clauses = [
      `'${deps.escapeDriveQueryLiteral(relayFolderId)}' in parents`,
      "trashed = false",
      `mimeType != '${GDRIVE_FOLDER_MIME}'`,
      `mimeType != '${GDRIVE_SHORTCUT_MIME}'`,
    ];
    if (roomId) {
      clauses.push(
        `appProperties has { key='${GDRIVE_RELAY_ROOM_PROP_KEY}' and value='${deps.escapeDriveQueryLiteral(roomId)}' }`,
      );
    }

    const params = new URLSearchParams({
      q: clauses.join(" and "),
      fields: `nextPageToken,files(${RELAY_FILE_FIELDS})`,
      pageSize: String(pageSize),
      orderBy: "createdTime desc",
    });
    if (pageToken) params.set("pageToken", pageToken);

    const accessToken = await deps.getAccessToken();
    const data = await deps.fetchDriveJson(`/drive/v3/files?${params.toString()}`, accessToken);
    const rawFiles = Array.isArray(data.files) ? data.files : [];
    const files = rawFiles
      .map((item) => (item && typeof item === "object" ? normalizeRelayFileMeta(item as Record<string, unknown>) : null))
      .filter((f): f is RelayDriveFileMeta => f !== null)
      .filter((f) => isContainedRelayFile(f, relayFolderId))
      .filter((f) => !roomId || f.appProperties[GDRIVE_RELAY_ROOM_PROP_KEY] === roomId)
      .slice(0, pageSize)
      .map((f) => toRelayRef(f));

    return jsonNoStore({
      ok: true,
      relay_folder_id: relayFolderId,
      relay_folder_name: conn.relay_folder_name ?? null,
      files,
      next_page_token: typeof data.nextPageToken === "string" ? data.nextPageToken : null,
    });
  }

  async function handleDownload(fileIdRaw: string): Promise<Response> {
    const conn = requireRelayConnection();
    const fileId = deps.validateDriveId(fileIdRaw);
    if (!fileId) {
      return jsonNoStore({ error: "invalid_file_id", message: "Invalid Google Drive file ID format" }, 400);
    }

    const accessToken = await deps.getAccessToken();
    const meta = await assertContainedFile(fileId, conn.relay_folder_id, accessToken);

    const res = await deps.pinnedFetch(
      `${pinnedApiOrigin}/drive/v3/files/${encodeURIComponent(fileId)}?alt=media`,
      pinnedApiOrigin,
      {
        method: "GET",
        headers: { Authorization: `Bearer ${accessToken}` },
      },
      httpTimeoutMs,
    );
    if (res.status === 401) {
      deps.clearAccessTokenCache();
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (res.status === 404) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(404, "file_not_found", "Google Drive file not found");
    }
    if (!res.ok) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(502, "gdrive_download_failed", `Google Drive download returned HTTP ${res.status}`);
    }

    const headers = new Headers({
      "Content-Type": safeDownloadContentType(meta.mimeType),
      "Content-Disposition": buildAttachmentContentDisposition(meta.name),
      "X-Content-Type-Options": "nosniff",
      "Cache-Control": "no-store",
    });
    const upstreamLen = res.headers.get("content-length");
    if (upstreamLen && /^\d+$/.test(upstreamLen.trim())) {
      headers.set("Content-Length", upstreamLen.trim());
    }
    return new Response(res.body, { status: 200, headers });
  }

  async function handleDelete(fileIdRaw: string): Promise<Response> {
    const conn = requireRelayConnection();
    const fileId = deps.validateDriveId(fileIdRaw);
    if (!fileId) {
      return jsonNoStore({ error: "invalid_file_id", message: "Invalid Google Drive file ID format" }, 400);
    }

    const accessToken = await deps.getAccessToken();
    await assertContainedFile(fileId, conn.relay_folder_id, accessToken);

    const res = await deps.pinnedFetch(
      `${pinnedApiOrigin}/drive/v3/files/${encodeURIComponent(fileId)}`,
      pinnedApiOrigin,
      {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      },
      httpTimeoutMs,
    );
    if (res.status === 401) {
      deps.clearAccessTokenCache();
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(401, "gdrive_reauth_required", "Google Drive access token rejected");
    }
    if (res.status === 404) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(404, "file_not_found", "Google Drive file not found");
    }
    if (!res.ok) {
      try { await res.body?.cancel(); } catch { /* best effort */ }
      throw new GdriveRelayHttpError(502, "gdrive_api_error", `Google Drive delete returned HTTP ${res.status}`);
    }
    try { await res.body?.cancel(); } catch { /* best effort */ }
    return jsonNoStore({ ok: true, deleted: true, file_id: fileId });
  }

  async function handleRoute(req: Request, url: URL, path: string, method: string): Promise<Response | null> {
    if (!path.startsWith("/api/integrations/gdrive/relay/")) return null;

    if (method === "POST" && path === "/api/integrations/gdrive/relay/upload") {
      return await handleUpload(req, url);
    }
    if (method === "GET" && path === "/api/integrations/gdrive/relay/files") {
      return await handleListFiles(url);
    }
    const downloadMatch = /^\/api\/integrations\/gdrive\/relay\/files\/([^/]+)\/download$/.exec(path);
    if (method === "GET" && downloadMatch) {
      return await handleDownload(downloadMatch[1]!);
    }
    const deleteMatch = /^\/api\/integrations\/gdrive\/relay\/files\/([^/]+)$/.exec(path);
    if (method === "DELETE" && deleteMatch) {
      return await handleDelete(deleteMatch[1]!);
    }

    return jsonNoStore({ error: "not_found", message: "Google Drive relay route not found" }, 404);
  }

  return {
    maxBytes,
    handleRoute,
    ensureRelayFolder,
    isRelayScopeEnabled: () => isRelayScopeEnabled(deps.getConnection()),
  };
}

export type GdriveRelayModule = ReturnType<typeof createGdriveRelayModule>;
