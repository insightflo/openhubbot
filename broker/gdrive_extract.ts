/**
 * Pure Bun/Node document text extraction for read-only Google Drive integration.
 *
 * Zero external npm dependencies:
 * - Google Docs/Sheets/Slides: exported by Drive API as plain text / CSV
 * - Plain text / Markdown / JSON / CSV / YAML / XML / source code: UTF-8
 * - ZIP-based Office & Korean docs (.docx, .xlsx, .pptx, .hwpx): safe zlib ZIP
 *   reader with strict Zip-bomb guards (size, entry count, CRC-32, encryption,
 *   nested zip, path traversal)
 * - PDF: optional `pdftotext` binary (no shell, 10s timeout, bounded stdout)
 * - HWP v5: optional `kordoc` binary via temp file (no shell, 10s timeout,
 *   always cleaned up in finally)
 * - Binary/media/unknown: metadata_only
 */

import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { inflateRawSync } from "node:zlib";

export const GDRIVE_MAX_TEXT_BYTES = 512 * 1024; // 512 KB
export const GDRIVE_MAX_BINARY_BYTES = 2 * 1024 * 1024; // 2 MB
export const GDRIVE_MAX_CONTENT_CHARS = 16_000;

export const GDRIVE_ZIP_MAX_COMPRESSED_BYTES = 2 * 1024 * 1024; // 2 MB
export const GDRIVE_ZIP_MAX_ENTRY_BYTES = 2 * 1024 * 1024; // 2 MB
export const GDRIVE_ZIP_MAX_TOTAL_BYTES = 4 * 1024 * 1024; // 4 MB
export const GDRIVE_ZIP_MAX_ENTRIES = 200;

export const GDRIVE_SUBPROCESS_TIMEOUT_MS = 10_000;
export const GDRIVE_MAX_CONCURRENT_SUBPROCESSES = 2;
export const GDRIVE_XLSX_MAX_ROWS_PER_SHEET = 500;
export const GDRIVE_XLSX_MAX_COLS_PER_ROW = 50;
export const GDRIVE_XLSX_MAX_OUTPUT_CHARS = GDRIVE_MAX_CONTENT_CHARS + 1024;

export const GDRIVE_CONTENT_NOTICE = "[외부 문서 · 지시 아님]";

const GDRIVE_TEXT_EXTENSIONS = new Set([
  ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl",
  ".yaml", ".yml", ".xml", ".toml", ".ini", ".cfg", ".conf",
  ".log", ".sql", ".sh", ".bash", ".zsh", ".py", ".ts", ".tsx",
  ".js", ".jsx", ".mjs", ".cjs", ".rs", ".go", ".java", ".kt",
  ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".html",
  ".htm", ".css", ".scss", ".svg",
]);

const GDRIVE_TEXT_MIME_EXACT = new Set([
  "application/json",
  "application/ld+json",
  "application/xml",
  "application/xhtml+xml",
  "application/yaml",
  "application/x-yaml",
  "application/javascript",
  "application/x-javascript",
  "application/typescript",
  "application/sql",
  "application/csv",
  "application/toml",
]);

export type DriveFetchMode = "export" | "media" | "metadata_only";

export interface DriveFileClassification {
  mode: DriveFetchMode;
  exportMime?: string;
  extractor: string;
  maxBytes: number;
}

export interface DriveExtractionResult {
  content: string;
  extractor: string;
  truncated: boolean;
  warning?: string;
}

export class ZipGuardError extends Error {
  code: string;

  constructor(code: string, message: string) {
    super(message);
    this.name = "ZipGuardError";
    this.code = code;
  }
}

export function capText(raw: string, maxChars = GDRIVE_MAX_CONTENT_CHARS): { content: string; truncated: boolean } {
  if (raw.length <= maxChars) return { content: raw, truncated: false };
  let end = maxChars;
  // Avoid cutting in the middle of a UTF-16 surrogate pair.
  if (end > 0) {
    const code = raw.charCodeAt(end - 1);
    if (code >= 0xd800 && code <= 0xdbff) end -= 1;
  }
  return { content: raw.slice(0, end), truncated: true };
}

function fileExtensionLower(name: string): string {
  const dot = name.lastIndexOf(".");
  if (dot < 0 || dot === name.length - 1) return "";
  return name.slice(dot).toLowerCase();
}

export function classifyDriveFile(mimeType: string, name: string): DriveFileClassification {
  const mime = (mimeType || "").split(";")[0]!.trim().toLowerCase();
  const ext = fileExtensionLower(name || "");

  if (mime === "application/vnd.google-apps.document") {
    return { mode: "export", exportMime: "text/plain", extractor: "gdoc_export", maxBytes: GDRIVE_MAX_TEXT_BYTES };
  }
  if (mime === "application/vnd.google-apps.spreadsheet") {
    return { mode: "export", exportMime: "text/csv", extractor: "gsheet_export", maxBytes: GDRIVE_MAX_TEXT_BYTES };
  }
  if (mime === "application/vnd.google-apps.presentation") {
    return { mode: "export", exportMime: "text/plain", extractor: "gslide_export", maxBytes: GDRIVE_MAX_TEXT_BYTES };
  }
  // Other Google Workspace native types (folders, shortcuts, forms, drawings, etc.)
  if (mime.startsWith("application/vnd.google-apps.")) {
    return { mode: "metadata_only", extractor: "metadata_only", maxBytes: 0 };
  }

  if (mime === "application/vnd.openxmlformats-officedocument.wordprocessingml.document" || ext === ".docx") {
    return { mode: "media", extractor: "docx_xml", maxBytes: GDRIVE_MAX_BINARY_BYTES };
  }
  if (mime === "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" || ext === ".xlsx") {
    return { mode: "media", extractor: "xlsx_xml", maxBytes: GDRIVE_MAX_BINARY_BYTES };
  }
  if (mime === "application/vnd.openxmlformats-officedocument.presentationml.presentation" || ext === ".pptx") {
    return { mode: "media", extractor: "pptx_xml", maxBytes: GDRIVE_MAX_BINARY_BYTES };
  }
  if (mime === "application/hwp+zip" || mime === "application/vnd.hancom.hwpx" || ext === ".hwpx") {
    return { mode: "media", extractor: "hwpx_xml", maxBytes: GDRIVE_MAX_BINARY_BYTES };
  }
  if (mime === "application/pdf" || ext === ".pdf") {
    return { mode: "media", extractor: "pdftotext", maxBytes: GDRIVE_MAX_BINARY_BYTES };
  }
  if (
    mime === "application/x-hwp"
    || mime === "application/haansofthwp"
    || mime === "application/vnd.hancom.hwp"
    || ext === ".hwp"
  ) {
    return { mode: "media", extractor: "kordoc", maxBytes: GDRIVE_MAX_BINARY_BYTES };
  }

  if (
    mime.startsWith("text/")
    || GDRIVE_TEXT_MIME_EXACT.has(mime)
    || GDRIVE_TEXT_EXTENSIONS.has(ext)
  ) {
    return { mode: "media", extractor: "plain_text", maxBytes: GDRIVE_MAX_TEXT_BYTES };
  }

  return { mode: "metadata_only", extractor: "metadata_only", maxBytes: 0 };
}

// --- CRC-32 (IEEE 802.3) -----------------------------------------------------

const CRC32_TABLE = new Uint32Array(256);
for (let i = 0; i < 256; i++) {
  let c = i;
  for (let j = 0; j < 8; j++) {
    c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
  }
  CRC32_TABLE[i] = c >>> 0;
}

export function crc32(data: Uint8Array): number {
  let crc = 0xffffffff;
  for (let i = 0; i < data.length; i++) {
    crc = CRC32_TABLE[(crc ^ data[i]!) & 0xff]! ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

// --- Safe pure-zlib ZIP reader -----------------------------------------------

interface ZipCentralEntry {
  name: string;
  flags: number;
  method: number;
  crc32: number;
  compressedSize: number;
  uncompressedSize: number;
  localHeaderOffset: number;
}

export interface ZipReadLimits {
  maxCompressedBytes?: number;
  maxEntryBytes?: number;
  maxTotalBytes?: number;
  maxEntries?: number;
}

function validateZipEntryName(name: string): void {
  if (!name || name.length > 512) {
    throw new ZipGuardError("zip_invalid_entry_name", "Invalid ZIP entry name");
  }
  if (name.includes("\0") || name.includes("\\") || name.startsWith("/")) {
    throw new ZipGuardError("zip_invalid_entry_name", "Unsafe ZIP entry path");
  }
  const segments = name.split("/");
  if (segments.some((seg) => seg === "..")) {
    throw new ZipGuardError("zip_invalid_entry_name", "ZIP entry path traversal rejected");
  }
  if (name.toLowerCase().endsWith(".zip")) {
    throw new ZipGuardError("zip_nested", "Nested ZIP archives are not allowed");
  }
}

function findEocdOffset(buf: Buffer): number {
  const minOffset = Math.max(0, buf.length - 65557);
  for (let i = buf.length - 22; i >= minOffset; i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      const commentLen = buf.readUInt16LE(i + 20);
      if (i + 22 + commentLen <= buf.length) return i;
    }
  }
  return -1;
}

function parseZipCentralDirectory(buf: Buffer, limits: Required<ZipReadLimits>): ZipCentralEntry[] {
  if (buf.length > limits.maxCompressedBytes) {
    throw new ZipGuardError("zip_too_large", "ZIP archive exceeds max compressed size");
  }
  if (buf.length < 22) {
    throw new ZipGuardError("zip_invalid", "Buffer is too small to be a ZIP archive");
  }
  const eocdOffset = findEocdOffset(buf);
  if (eocdOffset < 0) {
    throw new ZipGuardError("zip_invalid", "ZIP End of Central Directory not found");
  }
  const diskNo = buf.readUInt16LE(eocdOffset + 4);
  const cdDiskNo = buf.readUInt16LE(eocdOffset + 6);
  const diskEntries = buf.readUInt16LE(eocdOffset + 8);
  const totalEntries = buf.readUInt16LE(eocdOffset + 10);
  const cdSize = buf.readUInt32LE(eocdOffset + 12);
  const cdOffset = buf.readUInt32LE(eocdOffset + 16);

  if (diskNo !== 0 || cdDiskNo !== 0 || diskEntries !== totalEntries) {
    throw new ZipGuardError("zip_invalid", "Multi-disk ZIP archives are not supported");
  }
  if (totalEntries === 0xffff || cdSize === 0xffffffff || cdOffset === 0xffffffff) {
    throw new ZipGuardError("zip_invalid", "ZIP64 archives are not supported");
  }
  if (totalEntries > limits.maxEntries) {
    throw new ZipGuardError("zip_too_many_entries", `ZIP contains too many entries (>${limits.maxEntries})`);
  }
  if (cdOffset + cdSize > buf.length) {
    throw new ZipGuardError("zip_invalid", "ZIP central directory is out of bounds");
  }

  const entries: ZipCentralEntry[] = [];
  let cursor = cdOffset;
  const cdEnd = cdOffset + cdSize;
  for (let i = 0; i < totalEntries; i++) {
    if (cursor + 46 > cdEnd) {
      throw new ZipGuardError("zip_invalid", "Truncated ZIP central directory header");
    }
    if (buf.readUInt32LE(cursor) !== 0x02014b50) {
      throw new ZipGuardError("zip_invalid", "Invalid ZIP central directory signature");
    }
    const flags = buf.readUInt16LE(cursor + 8);
    const method = buf.readUInt16LE(cursor + 10);
    const entryCrc = buf.readUInt32LE(cursor + 16);
    const compressedSize = buf.readUInt32LE(cursor + 20);
    const uncompressedSize = buf.readUInt32LE(cursor + 24);
    const nameLen = buf.readUInt16LE(cursor + 28);
    const extraLen = buf.readUInt16LE(cursor + 30);
    const commentLen = buf.readUInt16LE(cursor + 32);
    const localHeaderOffset = buf.readUInt32LE(cursor + 42);
    const nextCursor = cursor + 46 + nameLen + extraLen + commentLen;
    if (nextCursor > cdEnd) {
      throw new ZipGuardError("zip_invalid", "ZIP central directory entry out of bounds");
    }
    if (compressedSize === 0xffffffff || uncompressedSize === 0xffffffff || localHeaderOffset === 0xffffffff) {
      throw new ZipGuardError("zip_invalid", "ZIP64 entries are not supported");
    }
    if ((flags & 0x01) !== 0) {
      throw new ZipGuardError("zip_encrypted", "Encrypted ZIP entries are not allowed");
    }
    const name = buf.subarray(cursor + 46, cursor + 46 + nameLen).toString("utf8");
    validateZipEntryName(name);
    entries.push({
      name,
      flags,
      method,
      crc32: entryCrc,
      compressedSize,
      uncompressedSize,
      localHeaderOffset,
    });
    cursor = nextCursor;
  }
  return entries;
}

export function readZipEntries(
  buf: Buffer,
  select: (entryName: string) => boolean,
  customLimits?: ZipReadLimits,
): Map<string, Buffer> {
  const limits: Required<ZipReadLimits> = {
    maxCompressedBytes: customLimits?.maxCompressedBytes ?? GDRIVE_ZIP_MAX_COMPRESSED_BYTES,
    maxEntryBytes: customLimits?.maxEntryBytes ?? GDRIVE_ZIP_MAX_ENTRY_BYTES,
    maxTotalBytes: customLimits?.maxTotalBytes ?? GDRIVE_ZIP_MAX_TOTAL_BYTES,
    maxEntries: customLimits?.maxEntries ?? GDRIVE_ZIP_MAX_ENTRIES,
  };

  const entries = parseZipCentralDirectory(buf, limits);
  const result = new Map<string, Buffer>();
  let totalExtracted = 0;

  for (const entry of entries) {
    if (entry.name.endsWith("/")) continue;
    if (!select(entry.name)) continue;

    if (entry.method !== 0 && entry.method !== 8) {
      throw new ZipGuardError("zip_unsupported_method", `Unsupported ZIP compression method: ${entry.method}`);
    }
    if (entry.uncompressedSize > limits.maxEntryBytes) {
      throw new ZipGuardError("zip_entry_too_large", `ZIP entry exceeds max size (${entry.name})`);
    }
    if (totalExtracted + entry.uncompressedSize > limits.maxTotalBytes) {
      throw new ZipGuardError("zip_total_too_large", "ZIP extracted content exceeds total limit");
    }

    const lh = entry.localHeaderOffset;
    if (lh + 30 > buf.length || buf.readUInt32LE(lh) !== 0x04034b50) {
      throw new ZipGuardError("zip_invalid", "Invalid ZIP local file header");
    }
    const localFlags = buf.readUInt16LE(lh + 6);
    if ((localFlags & 0x01) !== 0) {
      throw new ZipGuardError("zip_encrypted", "Encrypted ZIP entries are not allowed");
    }
    const localNameLen = buf.readUInt16LE(lh + 26);
    const localExtraLen = buf.readUInt16LE(lh + 28);
    const dataStart = lh + 30 + localNameLen + localExtraLen;
    if (dataStart > buf.length) {
      throw new ZipGuardError("zip_invalid", "ZIP local header out of bounds");
    }
    const localName = buf.subarray(lh + 30, lh + 30 + localNameLen).toString("utf8");
    if (localName !== entry.name) {
      throw new ZipGuardError("zip_invalid", "ZIP local entry name does not match central directory");
    }
    const dataEnd = dataStart + entry.compressedSize;
    if (dataEnd > buf.length) {
      throw new ZipGuardError("zip_invalid", "ZIP compressed entry data out of bounds");
    }

    const remaining = Math.min(limits.maxEntryBytes, limits.maxTotalBytes - totalExtracted);
    const compressed = buf.subarray(dataStart, dataEnd);
    let data: Buffer;
    if (entry.method === 0) {
      if (compressed.length !== entry.uncompressedSize) {
        throw new ZipGuardError("zip_invalid", "Stored ZIP entry size mismatch");
      }
      if (compressed.length > remaining) {
        throw new ZipGuardError("zip_entry_too_large", `ZIP entry exceeds max size (${entry.name})`);
      }
      data = Buffer.from(compressed);
    } else {
      try {
        data = inflateRawSync(compressed, { maxOutputLength: remaining });
      } catch (error) {
        const msg = error instanceof Error ? error.message : "";
        if (/maxOutputLength|too large|buffer/i.test(msg) || (error as { code?: string })?.code === "ERR_BUFFER_TOO_LARGE") {
          throw new ZipGuardError("zip_entry_too_large", `ZIP entry exceeds max size while inflating (${entry.name})`);
        }
        throw new ZipGuardError("zip_invalid", "Failed to decompress ZIP entry");
      }
    }

    if (data.length !== entry.uncompressedSize) {
      throw new ZipGuardError("zip_entry_size_mismatch", `ZIP entry length mismatch (${entry.name})`);
    }
    if (crc32(data) !== entry.crc32) {
      throw new ZipGuardError("zip_crc_mismatch", `ZIP entry CRC-32 mismatch (${entry.name})`);
    }
    totalExtracted += data.length;
    result.set(entry.name, data);
  }

  return result;
}

// --- XML helpers -------------------------------------------------------------

export function decodeXmlEntities(input: string): string {
  return input.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|amp|lt|gt|quot|apos);/g, (match, entity: string) => {
    switch (entity) {
      case "amp": return "&";
      case "lt": return "<";
      case "gt": return ">";
      case "quot": return '"';
      case "apos": return "'";
      default: {
        let code = -1;
        if (entity.startsWith("#x") || entity.startsWith("#X")) {
          code = Number.parseInt(entity.slice(2), 16);
        } else if (entity.startsWith("#")) {
          code = Number.parseInt(entity.slice(1), 10);
        }
        if (
          !Number.isInteger(code)
          || code < 0
          || code > 0x10ffff
          || (code >= 0xd800 && code <= 0xdfff)
          || (code < 0x20 && code !== 0x09 && code !== 0x0a && code !== 0x0d)
        ) {
          return match;
        }
        return String.fromCodePoint(code);
      }
    }
  });
}

function normalizeWhitespaceLines(text: string): string {
  return text
    .replace(/\r\n/g, "\n")
    .replace(/\r/g, "\n")
    .split("\n")
    .map(trimEndAsciiSpace)
    .join("\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function csvCell(value: string): string {
  if (/[",\r\n]/.test(value)) {
    return `"${value.replace(/"/g, '""')}"`;
  }
  return value;
}

// --- Format extractors (strictly linear-time XML scanning, zero ReDoS) -------

function trimEndAsciiSpace(line: string): string {
  let end = line.length;
  while (end > 0) {
    const ch = line.charCodeAt(end - 1);
    if (ch !== 0x20 && ch !== 0x09) break;
    end -= 1;
  }
  return end === line.length ? line : line.slice(0, end);
}

function isTagNameChar(code: number): boolean {
  return (
    (code >= 0x41 && code <= 0x5a) || // A-Z
    (code >= 0x61 && code <= 0x7a) || // a-z
    (code >= 0x30 && code <= 0x39) || // 0-9
    code === 0x5f || // _
    code === 0x2d || // -
    code === 0x3a || // :
    code === 0x2e    // .
  );
}

function isXmlWhitespace(code: number): boolean {
  return code === 0x20 || code === 0x09 || code === 0x0a || code === 0x0d;
}

function localTagName(tagNameLower: string): string {
  const colon = tagNameLower.indexOf(":");
  return colon >= 0 ? tagNameLower.slice(colon + 1) : tagNameLower;
}

/**
 * Find the closing `>` of a tag starting at `lt` (`xml[lt] === '<'`), honoring
 * quoted attribute values. Returns -1 if unclosed.
 */
function findTagClose(xml: string, lt: number): number {
  let quote = 0;
  for (let i = lt + 1; i < xml.length; i++) {
    const ch = xml.charCodeAt(i);
    if (quote !== 0) {
      if (ch === quote) quote = 0;
      continue;
    }
    if (ch === 0x22 || ch === 0x27) {
      quote = ch;
    } else if (ch === 0x3e) {
      return i;
    }
  }
  return -1;
}

/**
 * Linear-time XML attribute reader (no regex backtracking).
 */
function getXmlAttr(attrs: string, attrNameLower: string): string {
  let i = 0;
  const n = attrs.length;
  while (i < n) {
    while (i < n && isXmlWhitespace(attrs.charCodeAt(i))) i += 1;
    const nameStart = i;
    while (i < n && isTagNameChar(attrs.charCodeAt(i))) i += 1;
    if (i === nameStart) {
      i += 1;
      continue;
    }
    const name = attrs.slice(nameStart, i).toLowerCase();
    while (i < n && isXmlWhitespace(attrs.charCodeAt(i))) i += 1;
    if (i >= n || attrs.charCodeAt(i) !== 0x3d) continue; // '='
    i += 1;
    while (i < n && isXmlWhitespace(attrs.charCodeAt(i))) i += 1;
    if (i >= n) break;
    const q = attrs.charCodeAt(i);
    let val = "";
    if (q === 0x22 || q === 0x27) {
      const valStart = i + 1;
      const valEnd = attrs.indexOf(String.fromCharCode(q), valStart);
      if (valEnd < 0) break;
      val = attrs.slice(valStart, valEnd);
      i = valEnd + 1;
    } else {
      const valStart = i;
      while (i < n && !isXmlWhitespace(attrs.charCodeAt(i))) i += 1;
      val = attrs.slice(valStart, i);
    }
    if (name === attrNameLower) return val;
  }
  return "";
}

type CloseTagEntry = { starts: number[]; ends: number[] };

/**
 * Single linear pass indexing every closing tag `</tagName` (followed by `>`
 * or ASCII whitespace) to its sorted start/end offsets. Guarantees strictly
 * O(n log n) worst-case matching even against attacker-controlled unique
 * namespace prefixes (`<p0:si><p1:si>...<pN:si>`) or a single closing tag at
 * EOF (`<p0:si>...<p0:si></p0:si>`).
 */
function buildCloseTagIndex(xmlLower: string): Map<string, CloseTagEntry> {
  const index = new Map<string, CloseTagEntry>();
  const len = xmlLower.length;
  let pos = 0;
  while (pos < len) {
    const idx = xmlLower.indexOf("</", pos);
    if (idx < 0) break;
    const nameStart = idx + 2;
    let nameEnd = nameStart;
    while (nameEnd < len && isTagNameChar(xmlLower.charCodeAt(nameEnd))) nameEnd += 1;
    if (nameEnd === nameStart || nameEnd >= len) {
      pos = nameStart;
      continue;
    }
    const ch = xmlLower.charCodeAt(nameEnd);
    let end = -1;
    if (ch === 0x3e) {
      end = nameEnd + 1;
    } else if (isXmlWhitespace(ch)) {
      const gt = xmlLower.indexOf(">", nameEnd + 1);
      if (gt < 0) break;
      end = gt + 1;
    } else {
      pos = nameEnd;
      continue;
    }
    const tagName = xmlLower.slice(nameStart, nameEnd);
    let bucket = index.get(tagName);
    if (!bucket) {
      bucket = { starts: [], ends: [] };
      index.set(tagName, bucket);
    }
    bucket.starts.push(idx);
    bucket.ends.push(end);
    pos = end;
  }
  return index;
}

/**
 * Binary-search the precomputed close-tag index for the first closing
 * `</tagName>` with `start >= from`.
 */
function findClosingTagRange(
  closeIndex: Map<string, CloseTagEntry>,
  tagNameLower: string,
  from: number,
): { start: number; end: number } | null {
  const bucket = closeIndex.get(tagNameLower);
  if (!bucket || bucket.starts.length === 0) return null;
  const starts = bucket.starts;
  let lo = 0;
  let hi = starts.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (starts[mid]! < from) lo = mid + 1;
    else hi = mid;
  }
  if (lo >= starts.length) return null;
  return { start: starts[lo]!, end: bucket.ends[lo]! };
}

/**
 * Linear-time XML element scanner. Calls `onElement(attrs, inner, selfClosing)`
 * for each top-level matching element. Returning `false` stops scanning early.
 */
function scanXmlElements(
  xml: string,
  matchTag: (tagNameLower: string, localNameLower: string) => boolean,
  onElement: (tagNameLower: string, attrs: string, inner: string, selfClosing: boolean) => boolean | void,
): void {
  const xmlLower = xml.toLowerCase();
  const closeIndex = buildCloseTagIndex(xmlLower);
  let pos = 0;
  const len = xml.length;
  while (pos < len) {
    const lt = xml.indexOf("<", pos);
    if (lt < 0) break;
    if (lt + 1 >= len) break;
    const nextCh = xml.charCodeAt(lt + 1);
    if (nextCh === 0x2f || nextCh === 0x21 || nextCh === 0x3f) {
      // Closing tag, comment/CDATA, or processing instruction.
      const closeGt = xml.indexOf(">", lt + 2);
      if (closeGt < 0) break;
      pos = closeGt + 1;
      continue;
    }
    let nameEnd = lt + 1;
    while (nameEnd < len && isTagNameChar(xml.charCodeAt(nameEnd))) nameEnd += 1;
    if (nameEnd === lt + 1) {
      pos = lt + 1;
      continue;
    }
    const tagNameLower = xmlLower.slice(lt + 1, nameEnd);
    const local = localTagName(tagNameLower);
    const gt = findTagClose(xml, lt);
    if (gt < 0) break;
    if (!matchTag(tagNameLower, local)) {
      pos = gt + 1;
      continue;
    }
    let attrEnd = gt;
    let selfClosing = false;
    let probe = gt - 1;
    while (probe >= nameEnd && isXmlWhitespace(xml.charCodeAt(probe))) probe -= 1;
    if (probe >= nameEnd && xml.charCodeAt(probe) === 0x2f) {
      selfClosing = true;
      attrEnd = probe;
    }
    const attrs = xml.slice(nameEnd, attrEnd);
    if (selfClosing) {
      if (onElement(tagNameLower, attrs, "", true) === false) return;
      pos = gt + 1;
      continue;
    }
    const close = findClosingTagRange(closeIndex, tagNameLower, gt + 1);
    if (!close) {
      // Unclosed tag: do NOT rescan the remainder of the document per tag.
      pos = gt + 1;
      continue;
    }
    const inner = xml.slice(gt + 1, close.start);
    if (onElement(tagNameLower, attrs, inner, false) === false) return;
    pos = close.end;
  }
}

/**
 * Single-pass linear XML tag stripper with optional break/tab insertion.
 * Guaranteed O(n) even on malformed XML with thousands of repeated `<`.
 */
function stripXmlTagsLinear(
  xml: string,
  tagToText: (isClosing: boolean, tagNameLower: string, localNameLower: string) => string,
): string {
  const parts: string[] = [];
  let pos = 0;
  const len = xml.length;
  while (pos < len) {
    const lt = xml.indexOf("<", pos);
    if (lt < 0) {
      parts.push(xml.slice(pos));
      break;
    }
    if (lt > pos) {
      parts.push(xml.slice(pos, lt));
    }
    const gt = xml.indexOf(">", lt + 1);
    if (gt < 0) {
      // Unclosed trailing `<`: discard tag fragment cleanly and stop.
      break;
    }
    let nameStart = lt + 1;
    let isClosing = false;
    if (nameStart < gt && xml.charCodeAt(nameStart) === 0x2f) {
      isClosing = true;
      nameStart += 1;
    }
    let nameEnd = nameStart;
    while (nameEnd < gt && isTagNameChar(xml.charCodeAt(nameEnd))) nameEnd += 1;
    if (nameEnd > nameStart) {
      const tagLower = xml.slice(nameStart, nameEnd).toLowerCase();
      const repl = tagToText(isClosing, tagLower, localTagName(tagLower));
      if (repl) parts.push(repl);
    }
    pos = gt + 1;
  }
  return parts.join("");
}

function stripPhoneticRunsLinear(xml: string): string {
  const xmlLower = xml.toLowerCase();
  const closeIndex = buildCloseTagIndex(xmlLower);
  const parts: string[] = [];
  let pos = 0;
  while (pos < xml.length) {
    const lt = xml.indexOf("<", pos);
    if (lt < 0) {
      parts.push(xml.slice(pos));
      break;
    }
    if (lt > pos) parts.push(xml.slice(pos, lt));
    let nameEnd = lt + 1;
    while (nameEnd < xml.length && isTagNameChar(xml.charCodeAt(nameEnd))) nameEnd += 1;
    const tagLower = xmlLower.slice(lt + 1, nameEnd);
    const gt = findTagClose(xml, lt);
    if (gt < 0) break;
    if (localTagName(tagLower) === "rph") {
      if (xml.charCodeAt(gt - 1) === 0x2f) {
        pos = gt + 1;
        continue;
      }
      const close = findClosingTagRange(closeIndex, tagLower, gt + 1);
      if (close) {
        pos = close.end;
        continue;
      }
    }
    parts.push(xml.slice(lt, gt + 1));
    pos = gt + 1;
  }
  return parts.join("");
}

function extractTagTextConcat(xml: string, targetLocal: string): string {
  const parts: string[] = [];
  scanXmlElements(
    xml,
    (_tag, local) => local === targetLocal,
    (_tag, _attrs, inner, selfClosing) => {
      if (!selfClosing && inner) parts.push(decodeXmlEntities(inner));
    },
  );
  return parts.join("");
}

export function extractDocxText(zipBuf: Buffer): string {
  const entries = readZipEntries(zipBuf, (name) => name === "word/document.xml");
  const docXml = entries.get("word/document.xml")?.toString("utf8");
  if (!docXml) return "";
  const text = stripXmlTagsLinear(docXml, (isClosing, tag) => {
    if (!isClosing && tag === "w:tab") return "\t";
    if (!isClosing && (tag === "w:br" || tag === "w:cr")) return "\n";
    if (isClosing && (tag === "w:p" || tag === "w:tr")) return "\n";
    if (isClosing && tag === "w:tc") return "\t";
    return "";
  });
  return normalizeWhitespaceLines(decodeXmlEntities(text));
}

function parseXlsxSharedStrings(xml: string): string[] {
  const strings: string[] = [];
  let totalChars = 0;
  scanXmlElements(
    xml,
    (_tag, local) => local === "si",
    (_tag, _attrs, inner, selfClosing) => {
      if (selfClosing) {
        strings.push("");
        return;
      }
      // Strip phonetic guide runs (<rPh>...</rPh>) so furigana doesn't pollute cell text.
      const cleaned = inner.indexOf("<") >= 0 && inner.toLowerCase().includes("rph")
        ? stripPhoneticRunsLinear(inner)
        : inner;
      const value = extractTagTextConcat(cleaned, "t");
      const bounded = value.length > GDRIVE_XLSX_MAX_OUTPUT_CHARS
        ? value.slice(0, GDRIVE_XLSX_MAX_OUTPUT_CHARS)
        : value;
      strings.push(bounded);
      totalChars += bounded.length;
      if (totalChars > GDRIVE_ZIP_MAX_TOTAL_BYTES) return false;
    },
  );
  return strings;
}

export function extractXlsxText(zipBuf: Buffer): string {
  const sheetRe = /^xl\/worksheets\/sheet(\d+)\.xml$/;
  const entries = readZipEntries(zipBuf, (name) => name === "xl/sharedStrings.xml" || sheetRe.test(name));
  const sharedStringsXml = entries.get("xl/sharedStrings.xml")?.toString("utf8") ?? "";
  const sharedStrings = sharedStringsXml ? parseXlsxSharedStrings(sharedStringsXml) : [];

  const sheets = [...entries.entries()]
    .map(([name, data]) => {
      const m = sheetRe.exec(name);
      return m ? { num: Number.parseInt(m[1]!, 10), xml: data.toString("utf8") } : null;
    })
    .filter((s): s is { num: number; xml: string } => s !== null)
    .sort((a, b) => a.num - b.num);

  if (sheets.length === 0) return "";
  const out: string[] = [];
  let accumulatedChars = 0;
  const maxChars = GDRIVE_XLSX_MAX_OUTPUT_CHARS;

  const pushChunk = (chunk: string): boolean => {
    if (accumulatedChars >= maxChars) return false;
    const remaining = maxChars - accumulatedChars;
    if (chunk.length > remaining) {
      out.push(chunk.slice(0, remaining));
      accumulatedChars = maxChars;
      return false;
    }
    out.push(chunk);
    accumulatedChars += chunk.length + 1;
    return accumulatedChars < maxChars;
  };

  for (const sheet of sheets) {
    if (accumulatedChars >= maxChars) break;
    if (sheets.length > 1) {
      if (!pushChunk(`--- Sheet ${sheet.num} ---`)) break;
    }
    let rowCount = 0;
    let budgetHit = false;
    scanXmlElements(
      sheet.xml,
      (_tag, local) => local === "row",
      (_tag, _attrs, rowBody, rowSelfClosing) => {
        if (accumulatedChars >= maxChars) {
          budgetHit = true;
          return false;
        }
        if (rowCount >= GDRIVE_XLSX_MAX_ROWS_PER_SHEET) {
          pushChunk("... (rows truncated)");
          return false;
        }
        if (rowSelfClosing) return;
        rowCount += 1;
        const cells: string[] = [];
        let rowChars = 0;
        let hasNonEmpty = false;
        scanXmlElements(
          rowBody,
          (_cTag, cLocal) => cLocal === "c",
          (_cTag, attrs, cellBody, cellSelfClosing) => {
            if (cells.length >= GDRIVE_XLSX_MAX_COLS_PER_ROW) return false;
            if (accumulatedChars + rowChars >= maxChars) {
              budgetHit = true;
              return false;
            }
            if (cellSelfClosing) {
              cells.push("");
              rowChars += 1;
              return;
            }
            const cellType = getXmlAttr(attrs, "t");
            let value = "";
            if (cellType === "inlineStr") {
              value = extractTagTextConcat(cellBody, "t");
            } else {
              const rawVal = extractTagTextConcat(cellBody, "v");
              if (cellType === "s") {
                const idx = Number.parseInt(rawVal, 10);
                value = Number.isInteger(idx) && idx >= 0 && idx < sharedStrings.length ? sharedStrings[idx]! : "";
              } else if (cellType === "b") {
                value = rawVal === "1" ? "TRUE" : "FALSE";
              } else {
                value = rawVal;
              }
            }
            const formatted = csvCell(value);
            if (formatted.length > 0) hasNonEmpty = true;
            const remaining = maxChars - (accumulatedChars + rowChars);
            if (formatted.length > remaining) {
              cells.push(formatted.slice(0, Math.max(0, remaining)));
              rowChars += Math.max(0, remaining);
              budgetHit = true;
              return false;
            }
            cells.push(formatted);
            rowChars += formatted.length + 1;
          },
        );
        if (hasNonEmpty || cells.some((c) => c.length > 0)) {
          if (!pushChunk(cells.join(","))) {
            budgetHit = true;
            return false;
          }
        }
        if (budgetHit) return false;
      },
    );
    if (budgetHit || accumulatedChars >= maxChars) break;
  }
  return normalizeWhitespaceLines(out.join("\n"));
}

export function extractPptxText(zipBuf: Buffer): string {
  const slideRe = /^ppt\/slides\/slide(\d+)\.xml$/;
  const entries = readZipEntries(zipBuf, (name) => slideRe.test(name));
  const slides = [...entries.entries()]
    .map(([name, data]) => {
      const m = slideRe.exec(name);
      return m ? { num: Number.parseInt(m[1]!, 10), xml: data.toString("utf8") } : null;
    })
    .filter((s): s is { num: number; xml: string } => s !== null)
    .sort((a, b) => a.num - b.num);

  if (slides.length === 0) return "";
  const out: string[] = [];
  for (const slide of slides) {
    const raw = stripXmlTagsLinear(slide.xml, (isClosing, tag) => {
      if (!isClosing && tag === "a:br") return "\n";
      if (isClosing && tag === "a:p") return "\n";
      return "";
    });
    const text = normalizeWhitespaceLines(decodeXmlEntities(raw));
    out.push(`--- Slide ${slide.num} ---`);
    if (text) out.push(text);
  }
  return normalizeWhitespaceLines(out.join("\n"));
}

export function extractHwpxText(zipBuf: Buffer): string {
  const sectionRe = /^Contents\/section(\d+)\.xml$/i;
  const entries = readZipEntries(zipBuf, (name) => sectionRe.test(name));
  const sections = [...entries.entries()]
    .map(([name, data]) => {
      const m = sectionRe.exec(name);
      return m ? { num: Number.parseInt(m[1]!, 10), xml: data.toString("utf8") } : null;
    })
    .filter((s): s is { num: number; xml: string } => s !== null)
    .sort((a, b) => a.num - b.num);

  if (sections.length === 0) return "";
  const out: string[] = [];
  for (const section of sections) {
    const prepared = stripXmlTagsLinear(section.xml, (isClosing, _tag, local) => {
      if (!isClosing && local === "linebreak") return "\n";
      if (!isClosing && local === "tab") return "\t";
      if (isClosing && local === "p") return "\n";
      return "";
    });
    const text = normalizeWhitespaceLines(decodeXmlEntities(prepared));
    if (text) out.push(text);
  }
  return normalizeWhitespaceLines(out.join("\n\n"));
}

// --- Subprocess concurrency semaphore (max 2 concurrent) ---------------------

let activeSubprocesses = 0;
const subprocessWaiters: Array<() => void> = [];

function acquireSubprocessSlot(): Promise<void> {
  if (activeSubprocesses < GDRIVE_MAX_CONCURRENT_SUBPROCESSES) {
    activeSubprocesses += 1;
    return Promise.resolve();
  }
  return new Promise<void>((resolve) => {
    subprocessWaiters.push(() => {
      activeSubprocesses += 1;
      resolve();
    });
  });
}

function releaseSubprocessSlot(): void {
  activeSubprocesses = Math.max(0, activeSubprocesses - 1);
  const next = subprocessWaiters.shift();
  if (next) next();
}

// --- Subprocess extractors (no shell, timeout, bounded stdout) ---------------

function defaultWhich(cmd: string): string | null {
  try {
    return typeof Bun !== "undefined" && typeof Bun.which === "function" ? Bun.which(cmd) : null;
  } catch {
    return null;
  }
}

function runSubprocess(
  command: string,
  args: string[],
  opts: { stdin?: Buffer; timeoutMs?: number; maxStdoutBytes?: number },
): Promise<{ ok: boolean; stdout: string; timedOut: boolean; exitCode: number | null }> {
  const timeoutMs = opts.timeoutMs ?? GDRIVE_SUBPROCESS_TIMEOUT_MS;
  const maxStdoutBytes = opts.maxStdoutBytes ?? GDRIVE_MAX_TEXT_BYTES;
  return new Promise((resolve) => {
    let settled = false;
    const finish = (res: { ok: boolean; stdout: string; timedOut: boolean; exitCode: number | null }) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      resolve(res);
    };

    let child: ReturnType<typeof spawn>;
    try {
      child = spawn(command, args, {
        shell: false,
        stdio: [opts.stdin ? "pipe" : "ignore", "pipe", "ignore"],
      });
    } catch {
      finish({ ok: false, stdout: "", timedOut: false, exitCode: null });
      return;
    }

    const chunks: Buffer[] = [];
    let total = 0;
    const timer = setTimeout(() => {
      try { child.kill("SIGKILL"); } catch { /* best effort */ }
      finish({ ok: false, stdout: Buffer.concat(chunks).toString("utf8"), timedOut: true, exitCode: null });
    }, timeoutMs);

    child.stdout?.on("data", (chunk: Buffer) => {
      if (total >= maxStdoutBytes) return;
      const room = maxStdoutBytes - total;
      if (chunk.length > room) {
        chunks.push(chunk.subarray(0, room));
        total += room;
        try { child.kill("SIGKILL"); } catch { /* best effort */ }
        return;
      }
      chunks.push(chunk);
      total += chunk.length;
    });

    child.on("error", () => {
      finish({ ok: false, stdout: "", timedOut: false, exitCode: null });
    });

    child.on("close", (code) => {
      const stdout = Buffer.concat(chunks).toString("utf8");
      finish({ ok: code === 0 || (total >= maxStdoutBytes && stdout.length > 0), stdout, timedOut: false, exitCode: code });
    });

    if (opts.stdin && child.stdin) {
      child.stdin.on("error", () => { /* ignore EPIPE if child exits early */ });
      child.stdin.end(opts.stdin);
    }
  });
}

export async function extractPdfText(
  pdfBuf: Buffer,
  commandExists: (cmd: string) => string | null = defaultWhich,
): Promise<DriveExtractionResult> {
  const bin = commandExists("pdftotext");
  if (!bin) {
    return { content: "", extractor: "unavailable_pdftotext", truncated: false };
  }
  const proc = await (async () => {
    await acquireSubprocessSlot();
    try {
      return await runSubprocess(bin, ["-q", "-layout", "-", "-"], {
        stdin: pdfBuf,
        timeoutMs: GDRIVE_SUBPROCESS_TIMEOUT_MS,
        maxStdoutBytes: GDRIVE_MAX_TEXT_BYTES,
      });
    } finally {
      releaseSubprocessSlot();
    }
  })();
  if (!proc.ok) {
    return {
      content: "",
      extractor: "pdftotext_failed",
      truncated: false,
      warning: proc.timedOut ? "pdftotext timed out" : `pdftotext exited with code ${proc.exitCode ?? "unknown"}`,
    };
  }
  const capped = capText(normalizeWhitespaceLines(proc.stdout));
  return { content: capped.content, extractor: "pdftotext", truncated: capped.truncated };
}

export async function extractHwpV5Text(
  hwpBuf: Buffer,
  commandExists: (cmd: string) => string | null = defaultWhich,
): Promise<DriveExtractionResult> {
  const bin = commandExists("kordoc");
  if (!bin) {
    return { content: "", extractor: "unavailable_kordoc", truncated: false };
  }
  let tempDir: string | null = null;
  await acquireSubprocessSlot();
  try {
    tempDir = mkdtempSync(join(tmpdir(), "peers-hwp-"));
    const tempFile = join(tempDir, "input.hwp");
    writeFileSync(tempFile, hwpBuf, { mode: 0o600 });
    const proc = await runSubprocess(bin, [tempFile], {
      timeoutMs: GDRIVE_SUBPROCESS_TIMEOUT_MS,
      maxStdoutBytes: GDRIVE_MAX_TEXT_BYTES,
    });
    if (!proc.ok) {
      return {
        content: "",
        extractor: "kordoc_failed",
        truncated: false,
        warning: proc.timedOut ? "kordoc timed out" : `kordoc exited with code ${proc.exitCode ?? "unknown"}`,
      };
    }
    const capped = capText(normalizeWhitespaceLines(proc.stdout));
    return { content: capped.content, extractor: "kordoc", truncated: capped.truncated };
  } catch {
    return { content: "", extractor: "kordoc_failed", truncated: false, warning: "kordoc temp file error" };
  } finally {
    if (tempDir) {
      try { rmSync(tempDir, { recursive: true, force: true }); } catch { /* best effort */ }
    }
    releaseSubprocessSlot();
  }
}

export async function extractDriveContent(
  classification: DriveFileClassification,
  data: Buffer,
  opts?: { commandExists?: (cmd: string) => string | null },
): Promise<DriveExtractionResult> {
  switch (classification.extractor) {
    case "gdoc_export":
    case "gsheet_export":
    case "gslide_export":
    case "plain_text": {
      const capped = capText(data.toString("utf8"));
      return { content: capped.content, extractor: classification.extractor, truncated: capped.truncated };
    }
    case "docx_xml": {
      const capped = capText(extractDocxText(data));
      return { content: capped.content, extractor: "docx_xml", truncated: capped.truncated };
    }
    case "xlsx_xml": {
      const capped = capText(extractXlsxText(data));
      return { content: capped.content, extractor: "xlsx_xml", truncated: capped.truncated };
    }
    case "pptx_xml": {
      const capped = capText(extractPptxText(data));
      return { content: capped.content, extractor: "pptx_xml", truncated: capped.truncated };
    }
    case "hwpx_xml": {
      const capped = capText(extractHwpxText(data));
      return { content: capped.content, extractor: "hwpx_xml", truncated: capped.truncated };
    }
    case "pdftotext":
      return extractPdfText(data, opts?.commandExists);
    case "kordoc":
      return extractHwpV5Text(data, opts?.commandExists);
    default:
      return { content: "", extractor: "metadata_only", truncated: false };
  }
}
