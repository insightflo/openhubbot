// Speech to text on the hub's own computer with TinyASR: no API key, and the
// recording never leaves the hub. `peers-tinyasr` (services/tinyasr-stt) is a
// separate GPL-3.0-or-later program; this module only finds it, downloads the
// models it reads, and runs it once per recording.

import { createHash } from "node:crypto";
import { createWriteStream, existsSync, mkdirSync, renameSync, rmSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { Readable, Transform } from "node:stream";
import { pipeline } from "node:stream/promises";
import { createGunzip } from "node:zlib";

/** The upstream commit the model files are taken from. */
const MODEL_COMMIT = "39021c5372df3d311c9968583c60331e03ab097b";
const MODEL_BASE_URL = `https://raw.githubusercontent.com/dkaraush/tinyasr/${MODEL_COMMIT}/models`;

export interface ModelFile {
  /** File name once unpacked; the download is `<name>.gz`. */
  name: string;
  bytes: number;
  gzBytes: number;
  gzSha256: string;
}

const KO: ModelFile = { name: "ko.tzf", bytes: 42_241_406, gzBytes: 37_771_646, gzSha256: "90628502ceb88b0d06f7d47a0d01f2a2c5be7ff5df940050c8a58837396a24f0" };
const EN: ModelFile = { name: "en-ru-uk.tzf", bytes: 38_257_705, gzBytes: 33_400_935, gzSha256: "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53" };
const VAD: ModelFile = { name: "silero_vad.onnx", bytes: 2_204_103, gzBytes: 1_936_861, gzSha256: "4f4fd094f7d05a852d037c5c190c91fd2c0b87047f4f788da63ad7322e7fbc13" };
const LANGUAGE_ID: ModelFile = { name: "tinylid.bin", bytes: 4_443_098, gzBytes: 3_878_012, gzSha256: "3c5a84e8ef21c8245f07a9fe1f3ea2c0bf1366b2a2db7ecc26668d491ecf8e79" };

const MODELS: Record<string, ModelFile[]> = {
  ko: [KO, VAD],
  en: [EN, VAD],
  multi: [KO, EN, VAD, LANGUAGE_ID],
};

/** Recordings handled at once; the rest wait their turn. */
const MAX_RUNNING = 2;
const MAX_WAITING = 8;
/** The phone app gives up after 30 s. */
const RUN_TIMEOUT_MS = 25_000;

export type TinyAsrState = "ready" | "missing" | "downloading" | "failed" | "no_program";
export interface TinyAsrStatus { state: TinyAsrState; percent: number; detail: string }
export type TinyAsrResult =
  | { ok: true; text: string; language: string }
  | { ok: false; error: string; message: string; status: number };

export interface TinyAsrOptions {
  /** Folder the hub keeps its data in. */
  dataDir: string;
  env?: Record<string, string | undefined>;
  models?: Record<string, ModelFile[]>;
  baseUrl?: string;
  timeoutMs?: number;
}

/** `ko-KR` is `ko`; `multi` and `auto` listen for Korean or English. Null: not offered. */
export function tinyAsrLanguage(raw: string): "ko" | "en" | "multi" | null {
  const code = raw.trim().toLowerCase().split(/[-_]/)[0];
  if (code === "" || code === "ko") return "ko";
  if (code === "en") return "en";
  return code === "multi" || code === "auto" ? "multi" : null;
}

export function createTinyAsr(options: TinyAsrOptions) {
  const env = options.env ?? process.env;
  const models = options.models ?? MODELS;
  const baseUrl = (options.baseUrl ?? MODEL_BASE_URL).replace(/\/+$/, "");
  const modelDir = (env.PEERS_TINYASR_MODEL_DIR ?? "").trim() || join(options.dataDir, `tinyasr-${MODEL_COMMIT.slice(0, 8)}`);

  let download: { done: number; total: number } | null = null;
  let downloadError = "";
  let running = 0;
  const waiting: Array<() => void> = [];

  function program(): string | null {
    const configured = (env.PEERS_TINYASR_BIN ?? "").trim();
    if (configured) return existsSync(configured) ? configured : null;
    const exe = process.platform === "win32" ? "peers-tinyasr.exe" : "peers-tinyasr";
    const root = resolve(import.meta.dir, "..");
    const places = [join(root, "bin", exe), join(root, "services", "tinyasr-stt", "target", "release", exe)];
    return places.find((path) => existsSync(path)) ?? Bun.which(exe);
  }

  function installed(file: ModelFile): boolean {
    try {
      return statSync(join(modelDir, file.name)).size === file.bytes;
    } catch {
      return false;
    }
  }

  function status(language: string): TinyAsrStatus {
    if (!program()) {
      return {
        state: "no_program",
        percent: 0,
        detail: "이 허브에 TinyASR 프로그램이 없습니다. 허브 폴더의 services/tinyasr-stt에서 'cargo build --release --locked'를 실행해 주세요.",
      };
    }
    const files = models[tinyAsrLanguage(language) ?? "ko"];
    if (files.every(installed)) return { state: "ready", percent: 100, detail: "TinyASR 준비됨 (허브 안에서 처리 · 키 불필요)" };
    if (download) {
      const percent = Math.min(99, Math.floor((download.done / Math.max(1, download.total)) * 100));
      return { state: "downloading", percent, detail: `TinyASR 모델을 받는 중입니다 (${percent}%).` };
    }
    if (downloadError) return { state: "failed", percent: 0, detail: `TinyASR 모델을 받지 못했습니다: ${downloadError}` };
    return { state: "missing", percent: 0, detail: "TinyASR 모델이 아직 없습니다. 저장하면 내려받습니다." };
  }

  /** Streams one file: the hub keeps answering while 40 MB are unpacked. */
  async function fetchModel(file: ModelFile, progress: { done: number }): Promise<void> {
    const part = join(modelDir, `${file.name}.${process.pid}.part`);
    try {
      const res = await fetch(`${baseUrl}/${file.name}.gz`, { signal: AbortSignal.timeout(600_000) });
      if (!res.ok || !res.body) throw new Error(`${file.name}: HTTP ${res.status}`);
      const hash = createHash("sha256");
      let bytes = 0;
      const verify = new Transform({
        transform(chunk: Buffer, _encoding, next) {
          hash.update(chunk);
          bytes += chunk.length;
          progress.done += chunk.length;
          next(bytes > file.gzBytes ? new Error(`${file.name}: larger than expected`) : null, chunk);
        },
      });
      await pipeline(Readable.fromWeb(res.body as any), verify, createGunzip(), createWriteStream(part, { mode: 0o644 }));
      if (hash.digest("hex") !== file.gzSha256) throw new Error(`${file.name}: checksum mismatch`);
      renameSync(part, join(modelDir, file.name));
    } finally {
      rmSync(part, { force: true });
    }
  }

  /** Downloads what `language` still needs. One download at a time; never throws. */
  async function install(language: string): Promise<void> {
    const wanted = models[tinyAsrLanguage(language) ?? "ko"].filter((file) => !installed(file));
    if (!wanted.length || download) return;
    download = { done: 0, total: wanted.reduce((sum, file) => sum + file.gzBytes, 0) };
    downloadError = "";
    try {
      mkdirSync(modelDir, { recursive: true });
      for (const file of wanted) await fetchModel(file, download);
    } catch (err) {
      downloadError = err instanceof Error ? err.message : String(err);
      console.error(`[tinyasr] model download failed: ${downloadError}`);
    } finally {
      download = null;
    }
  }

  async function run(args: string[], stdin: Uint8Array | null): Promise<Record<string, unknown>> {
    const bin = program();
    if (!bin) throw new Error("program not found");
    // Lower priority than the hub itself.
    const nice = Bun.which("nice");
    const command = [...(nice ? [nice, "-n", "10"] : []), bin, args[0]!, "--models", modelDir, ...args.slice(1)];
    const proc = Bun.spawn(command, {
      stdin: stdin ?? "ignore",
      stdout: "pipe",
      stderr: "ignore",
      timeout: options.timeoutMs ?? RUN_TIMEOUT_MS,
      killSignal: "SIGKILL",
      // The hub's keys are none of this program's business.
      env: { PATH: env.PATH ?? "" },
    });
    const out = await new Response(proc.stdout).text();
    await proc.exited;
    if (proc.signalCode) throw new Error(proc.signalCode === "SIGKILL" ? "timeout" : `stopped (${proc.signalCode})`);
    try {
      return JSON.parse(out) as Record<string, unknown>;
    } catch {
      throw new Error(`exit ${proc.exitCode}`);
    }
  }

  async function takeTurn(): Promise<boolean> {
    if (running < MAX_RUNNING) {
      running += 1;
      return true;
    }
    if (waiting.length >= MAX_WAITING) return false;
    await new Promise<void>((go) => waiting.push(go)); // the turn is handed over, `running` stays
    return true;
  }

  function endTurn(): void {
    const next = waiting.shift();
    if (next) next();
    else running -= 1;
  }

  /** `wav`: 16 kHz mono 16-bit. */
  async function transcribe(wav: Uint8Array, rawLanguage: string): Promise<TinyAsrResult> {
    const language = tinyAsrLanguage(rawLanguage);
    if (!language) {
      return { ok: false, error: "unsupported_language", message: "TinyASR은 지금 한국어, 영어, 다국어(한국어·영어)를 받아씁니다.", status: 400 };
    }
    const now = status(language);
    if (now.state !== "ready") {
      if (now.state !== "no_program") void install(language);
      return { ok: false, error: "tinyasr_not_ready", message: now.state === "no_program" ? now.detail : "TinyASR 모델을 받는 중입니다. 잠시 뒤 다시 말씀해 주세요.", status: 503 };
    }
    if (!(await takeTurn())) {
      return { ok: false, error: "stt_busy", message: "음성 인식이 밀려 있습니다. 잠시 뒤 다시 말씀해 주세요.", status: 503 };
    }
    try {
      const answer = await run(["transcribe", "--lang", language, "--threads", "2"], wav);
      if (answer.ok !== true) throw new Error(String(answer.error ?? "unknown error"));
      return { ok: true, text: String(answer.text ?? "").trim(), language: String(answer.language ?? language) };
    } catch (err) {
      const reason = err instanceof Error ? err.message : String(err);
      const message = reason === "timeout" ? "녹음이 길어서 시간 안에 받아쓰지 못했습니다. 짧게 나눠 말씀해 주세요." : `TinyASR 전사 오류: ${reason}`;
      return { ok: false, error: "stt_local_error", message, status: 502 };
    } finally {
      endTurn();
    }
  }

  /** Loads the installed models once. */
  async function check(language: string): Promise<{ ok: boolean; detail: string }> {
    const now = status(language);
    if (now.state !== "ready") return { ok: false, detail: now.detail };
    try {
      const answer = await run(["check"], null);
      return answer.ok === true ? { ok: true, detail: now.detail } : { ok: false, detail: `TinyASR 오류: ${String(answer.error ?? "")}` };
    } catch (err) {
      return { ok: false, detail: `TinyASR 오류: ${err instanceof Error ? err.message : String(err)}` };
    }
  }

  return { status, install, transcribe, check, modelDir };
}
