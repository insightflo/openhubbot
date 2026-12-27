#!/usr/bin/env bun
/**
 * Starts the hub and its built-in HubBot together, without Docker.
 *
 *   bun scripts/start-hub.ts            this computer only, no hub token
 *   bun scripts/start-hub.ts --token    sign-in with a hub token kept in a 0600 file
 *   bun scripts/start-hub.ts --lan      --token, plus other devices on the same network
 *
 * `broker.remote-hub.ts` never starts HubBot by itself, so installs that run
 * `peers-hubbot` as their own service keep working unchanged. This script does
 * not start a second one either when HUBBOT_RUST_URL is set.
 */
import { createHash, randomBytes } from "node:crypto";
import { chmodSync, closeSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { homedir, networkInterfaces } from "node:os";
import { dirname, join, resolve } from "node:path";

export type Options = { token: boolean; lan: boolean; hubbot: boolean; envFile: string | null; help: boolean };

const REPO_ROOT = resolve(import.meta.dir, "..");
const HUBBOT_DEFAULT_PORT = 7898;
const RESTART_DELAYS_MS = [1_000, 2_000, 5_000, 10_000, 30_000];

export function parseArgs(argv: string[]): Options {
  const options: Options = { token: false, lan: false, hubbot: true, envFile: null, help: false };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]!;
    if (arg === "--token") options.token = true;
    else if (arg === "--lan") options.lan = options.token = true;
    else if (arg === "--no-hubbot") options.hubbot = false;
    else if (arg === "-h" || arg === "--help") options.help = true;
    else if (arg === "--env-file" || arg.startsWith("--env-file=")) {
      const value = arg === "--env-file" ? argv[++i] : arg.slice("--env-file=".length);
      if (!value) throw new Error("--env-file needs a path");
      options.envFile = value;
    } else throw new Error(`unknown option: ${arg}`);
  }
  return options;
}

export function parseEnvFile(content: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const raw of content.split(/\r?\n/)) {
    const match = /^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/.exec(raw);
    if (!match) continue;
    const value = match[2]!;
    const quoted = /^(["'])(.*)\1$/.exec(value);
    out[match[1]!] = quoted ? quoted[2]! : value;
  }
  return out;
}

export function hubbotAsset(platform: string = process.platform, arch: string = process.arch): string | null {
  const os = platform === "win32" ? "windows" : platform;
  const cpu = arch === "x64" ? "amd64" : arch;
  const name = `peers-hubbot-${os}-${cpu}${os === "windows" ? ".exe" : ""}`;
  const published = ["peers-hubbot-darwin-arm64", "peers-hubbot-linux-amd64", "peers-hubbot-linux-arm64", "peers-hubbot-windows-amd64.exe"];
  return published.includes(name) ? name : null;
}

export function checksumFor(name: string, checksums: string): string | null {
  for (const line of checksums.split(/\r?\n/)) {
    const match = /^([0-9a-fA-F]{64})\s+\*?(\S+)$/.exec(line.trim());
    if (match && match[2] === name) return match[1]!.toLowerCase();
  }
  return null;
}

function prefersKorean(env: NodeJS.ProcessEnv = process.env): boolean {
  const locale = env.LC_ALL || env.LC_MESSAGES || env.LANG || "";
  if (/^ko/i.test(locale)) return true;
  if (locale && !/^(C|POSIX)(\.|$)/i.test(locale)) return false;
  return /^ko/i.test(Intl.DateTimeFormat().resolvedOptions().locale);
}
const korean = prefersKorean();
const say = (ko: string, en: string): void => console.log(korean ? ko : en);
const warn = (ko: string, en: string): void => console.error(korean ? ko : en);

function writePrivate(path: string, content: string): void {
  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  // "wx": never overwrite a file that is already there.
  writeFileSync(path, content, { mode: 0o600, flag: "wx" });
}

async function portIsFree(port: number, host: string): Promise<boolean> {
  return await new Promise((done) => {
    const server = createServer();
    server.once("error", () => done(false));
    server.listen(port, host, () => server.close(() => done(true)));
  });
}

async function freePort(preferred: number): Promise<number> {
  if (await portIsFree(preferred, "127.0.0.1")) return preferred;
  return await new Promise((done, fail) => {
    const server = createServer();
    server.once("error", fail);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close(() => (address && typeof address === "object" ? done(address.port) : fail(new Error("no free port"))));
    });
  });
}

/** Programs are fetched over HTTPS only; a plain address works for this computer alone. */
export function isTrustedDownloadUrl(url: string): boolean {
  try {
    const { protocol, hostname } = new URL(url);
    return protocol === "https:" || (protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(hostname));
  } catch {
    return false;
  }
}

async function download(url: string): Promise<Uint8Array | null> {
  if (!isTrustedDownloadUrl(url)) throw new Error("the download address must start with https://");
  const response = await fetch(url, { redirect: "follow", signal: AbortSignal.timeout(180_000) });
  if (!isTrustedDownloadUrl(response.url)) throw new Error("the download was redirected to an address without https://");
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`${url}: HTTP ${response.status}`);
  return new Uint8Array(await response.arrayBuffer());
}

/** Path of a HubBot program that can run here, fetching the released one when needed. */
async function resolveHubbot(version: string, binDir: string): Promise<string | null> {
  const configured = (process.env.HUBBOT_BIN ?? "").trim();
  if (configured) {
    if (existsSync(configured)) return configured;
    warn(`HUBBOT_BIN 파일이 없어요: ${configured}`, `HUBBOT_BIN does not exist: ${configured}`);
    return null;
  }
  const exe = process.platform === "win32" ? ".exe" : "";
  // Left behind when an earlier download was cut off.
  if (existsSync(binDir)) for (const name of readdirSync(binDir)) if (name.endsWith(".part")) rmSync(join(binDir, name), { force: true });
  const built = join(REPO_ROOT, "services", "hubbot-rust", "target", "release", `peers-hubbot${exe}`);
  const configuredBase = (process.env.PEERS_RELEASE_BASE_URL ?? "").trim().replace(/\/+$/, "");
  if (!configuredBase && existsSync(built)) return built;
  const cached = join(binDir, `peers-hubbot-${version}${exe}`);
  if (existsSync(cached)) return cached;

  const asset = hubbotAsset();
  if (!asset) {
    warn(
      `이 컴퓨터(${process.platform}/${process.arch})용 허브봇 파일은 아직 없어요. Docker로 켜거나, Rust를 깔고 services/hubbot-rust 폴더에서 'cargo build --release --locked --bin peers-hubbot'을 실행한 뒤 다시 켜 주세요.`,
      `There is no prebuilt HubBot for ${process.platform}/${process.arch}. Use Docker, or install Rust, run 'cargo build --release --locked --bin peers-hubbot' in services/hubbot-rust, and start again.`,
    );
    return null;
  }
  const repo = "https://github.com/insightflo/openhubbot/releases";
  // Source newer than the last release: use the latest one, under its own file
  // name, so the matching version replaces it as soon as it is published.
  const latest = join(binDir, `peers-hubbot-latest-for-${version}${exe}`);
  const sources = configuredBase
    ? [{ base: configuredBase, target: cached }]
    : [{ base: `${repo}/download/v${version}`, target: cached }, { base: `${repo}/latest/download`, target: latest }];
  say("허브봇을 처음 한 번 내려받는 중이에요…", "Downloading HubBot (first start only)…");
  let reason = "not published yet";
  for (const { base, target } of sources) {
    if (existsSync(target)) return target;
    try {
      const sums = await download(`${base}/peers-hubbot-checksums.txt`);
      const expected = sums ? checksumFor(asset, new TextDecoder().decode(sums)) : null;
      if (!expected) continue;
      const data = await download(`${base}/${asset}`);
      if (!data) continue;
      const actual = createHash("sha256").update(data).digest("hex");
      if (actual !== expected) {
        warn("내려받은 허브봇 파일이 배포본과 달라서 쓰지 않았어요.", "The downloaded HubBot did not match its published checksum, so it was not used.");
        return null;
      }
      mkdirSync(binDir, { recursive: true, mode: 0o700 });
      const partial = `${target}.${process.pid}.part`;
      try {
        writeFileSync(partial, data, { mode: 0o755 });
        chmodSync(partial, 0o755);
        renameSync(partial, target);
      } finally {
        rmSync(partial, { force: true });
      }
      return target;
    } catch (error) {
      reason = error instanceof Error ? error.message : String(error);
    }
  }
  warn(
    `허브봇을 내려받지 못했어요 (${reason}). 인터넷 연결을 확인하고 다시 켜 주세요. 허브는 허브봇 없이 켤게요.`,
    `Could not download HubBot (${reason}). Check your connection and start again. Starting the hub without HubBot.`,
  );
  return null;
}

function usage(): void {
  say(
    `사용법: bun scripts/start-hub.ts [옵션]

허브와 허브봇을 함께 켭니다. 끄려면 Ctrl+C를 누르세요.

  --token            허브 토큰으로 로그인하게 합니다. 토큰은 ~/.peers-bridge/hub-server.env에 저장합니다.
  --lan              --token에 더해, 같은 네트워크의 다른 기기도 접속할 수 있게 합니다.
  --env-file <경로>  허브 설정 파일 (기본: ~/.peers-bridge/hub-server.env, 있을 때만)
  --no-hubbot        허브봇 없이 허브만 켭니다.
  -h, --help         이 도움말`,
    `Usage: bun scripts/start-hub.ts [options]

Starts the hub and HubBot together. Press Ctrl+C to stop.

  --token            Require a hub token to sign in. It is kept in ~/.peers-bridge/hub-server.env.
  --lan              --token, and let other devices on the same network connect.
  --env-file <path>  Hub settings file (default: ~/.peers-bridge/hub-server.env when it exists)
  --no-hubbot        Start the hub without HubBot.
  -h, --help         Show this help`,
  );
}

function lanAddress(): string | null {
  for (const entries of Object.values(networkInterfaces())) {
    for (const entry of entries ?? []) {
      if (entry.family === "IPv4" && !entry.internal) return entry.address;
    }
  }
  return null;
}

async function main(): Promise<void> {
  let options: Options;
  try {
    options = parseArgs(process.argv.slice(2));
  } catch (error) {
    console.error(`start-hub: ${error instanceof Error ? error.message : String(error)}`);
    usage();
    process.exit(2);
  }
  if (options.help) return usage();

  // The hub database, tokens, and logs are only for this user.
  process.umask(0o077);
  const version = readFileSync(join(REPO_ROOT, "VERSION"), "utf8").trim();
  const home = join(homedir(), ".peers-bridge");
  const envFile = options.envFile ? resolve(options.envFile) : join(home, "hub-server.env");
  const env: Record<string, string> = {};
  for (const [key, value] of Object.entries(process.env)) if (value !== undefined) env[key] = value;
  if (options.envFile && !existsSync(envFile)) {
    if (!options.token) {
      warn(`설정 파일이 없어요: ${envFile}`, `Settings file not found: ${envFile}`);
      process.exit(1);
    }
  }
  const loadEnvFile = (): void => {
    if (!existsSync(envFile)) return;
    for (const [key, value] of Object.entries(parseEnvFile(readFileSync(envFile, "utf8")))) env[key] ??= value;
  };
  loadEnvFile();
  if (options.lan) env.CLAUDE_PEERS_HOST = "0.0.0.0";
  const host = (env.CLAUDE_PEERS_HOST ?? "").trim() || "127.0.0.1";
  const port = Number.parseInt(env.CLAUDE_PEERS_PORT ?? env.PORT ?? "7899", 10);
  const localUrl = `http://127.0.0.1:${port}`;

  if (!(await portIsFree(port, host))) {
    warn(
      `${port}번 포트를 이미 쓰고 있어요. 허브가 벌써 켜져 있다면 ${localUrl}/dashboard 를 열면 돼요. 아니면 CLAUDE_PEERS_PORT로 다른 번호를 정해 주세요.`,
      `Port ${port} is already in use. If your hub is already running, open ${localUrl}/dashboard. Otherwise choose another port with CLAUDE_PEERS_PORT.`,
    );
    process.exit(1);
  }

  if (options.token && !(env.CLAUDE_PEERS_HUB_TOKEN ?? "").trim()) {
    if (existsSync(envFile)) {
      warn(
        `${envFile}에 CLAUDE_PEERS_HUB_TOKEN이 없어요. 한 줄 추가한 뒤 다시 켜 주세요.`,
        `${envFile} has no CLAUDE_PEERS_HUB_TOKEN. Add it and start again.`,
      );
      process.exit(1);
    }
    writePrivate(envFile, `CLAUDE_PEERS_HUB_TOKEN=${randomBytes(32).toString("hex")}\n`);
    delete env.CLAUDE_PEERS_HUB_TOKEN;
    loadEnvFile();
  }
  const token = (env.CLAUDE_PEERS_HUB_TOKEN ?? "").trim();

  // Keep using the database of a hub that was started before this script existed.
  const dataDir = join(home, "hub");
  if (!(env.CLAUDE_PEERS_DB ?? "").trim()) {
    const earlier = join(homedir(), ".claude-peers.db");
    if (existsSync(earlier)) env.CLAUDE_PEERS_DB = earlier;
    else {
      env.CLAUDE_PEERS_DB = join(dataDir, "peers.db");
      env.CLAUDE_PEERS_ATTACHMENT_DIR ??= join(dataDir, "attachments");
    }
  }

  let clientEnvNote: string | null = null;
  if (token) {
    const clientEnv = join(home, "hub.env");
    if (!existsSync(clientEnv)) {
      writePrivate(clientEnv, `CLAUDE_PEERS_BROKER_URL=${localUrl}\nCLAUDE_PEERS_BROKER_AUTH=Bearer ${token}\n`);
    } else if ((parseEnvFile(readFileSync(clientEnv, "utf8")).CLAUDE_PEERS_BROKER_AUTH ?? "").replace(/^Bearer\s+/i, "") !== token) {
      clientEnvNote = clientEnv;
    }
  }

  let stopping = false;
  const children = new Set<ReturnType<typeof Bun.spawn>>();
  const externalHubbot = Boolean((env.HUBBOT_RUST_URL ?? "").trim());
  const hubbotBin = options.hubbot && !externalHubbot ? await resolveHubbot(version, join(home, "bin")) : null;
  const logFile = join(home, "logs", "hubbot.log");
  let hubbotEnv: Record<string, string> | null = null;
  if (hubbotBin) {
    const hubbotPort = await freePort(HUBBOT_DEFAULT_PORT);
    env.HUBBOT_RUST_URL = `http://127.0.0.1:${hubbotPort}`;
    hubbotEnv = {
      ...env,
      HUBBOT_BIND_ADDR: `127.0.0.1:${hubbotPort}`,
      HUBBOT_BROKER_URL: localUrl,
      HUBBOT_DB_PATH: (env.HUBBOT_DB_PATH ?? "").trim() || join(dirname(env.CLAUDE_PEERS_DB!), "hubbot-rust.db"),
    };
    // Same rule as docker-entrypoint.sh: vault keys stay with the hub.
    delete hubbotEnv.CLAUDE_PEERS_VAULT_ADMIN_KEY;
    delete hubbotEnv.CLAUDE_PEERS_VAULT_MASTER_KEY;
    mkdirSync(dirname(logFile), { recursive: true, mode: 0o700 });
  }

  const hub = Bun.spawn([process.execPath, join(REPO_ROOT, "broker.remote-hub.ts")], {
    cwd: REPO_ROOT, env, stdin: "ignore", stdout: "inherit", stderr: "inherit",
  });
  children.add(hub);

  const stop = async (code: number): Promise<never> => {
    stopping = true;
    for (const child of children) child.kill("SIGTERM");
    await Promise.race([Promise.all([...children].map((child) => child.exited)), Bun.sleep(8_000)]);
    for (const child of children) if (child.exitCode === null) child.kill("SIGKILL");
    process.exit(code);
  };
  for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"] as const) {
    process.on(signal, () => { if (!stopping) void stop(0); });
  }
  void hub.exited.then((code) => { if (!stopping) void stop(code || 1); });

  const healthy = async (): Promise<boolean> => {
    for (let i = 0; i < 100 && !stopping; i += 1) {
      try {
        const response = await fetch(`${localUrl}/health`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: AbortSignal.timeout(1_000),
        });
        if (response.ok) return true;
      } catch { /* not listening yet */ }
      await Bun.sleep(100);
    }
    return false;
  };
  const hubUp = await healthy();
  if (stopping) return;

  const runHubbot = async (): Promise<void> => {
    let failures = 0;
    while (!stopping) {
      const startedAt = Date.now();
      const log = openSync(logFile, "a", 0o600);
      const child = Bun.spawn([hubbotBin!], { cwd: REPO_ROOT, env: hubbotEnv!, stdin: "ignore", stdout: log, stderr: log });
      closeSync(log);
      children.add(child);
      await child.exited;
      children.delete(child);
      if (stopping) return;
      failures = Date.now() - startedAt > 60_000 ? 1 : failures + 1;
      if (failures === 1 || failures === RESTART_DELAYS_MS.length) {
        warn(`허브봇이 멈춰서 다시 켜는 중이에요. 기록: ${logFile}`, `HubBot stopped and is being restarted. Log: ${logFile}`);
      }
      await Bun.sleep(RESTART_DELAYS_MS[Math.min(failures, RESTART_DELAYS_MS.length) - 1]!);
    }
  };
  if (hubbotBin) void runHubbot();

  if (!hubUp) {
    warn("허브가 아직 응답하지 않아요. 위의 메시지를 확인해 주세요.", "The hub is not answering yet. Check the messages above.");
    return;
  }
  const hubbotKo = hubbotBin ? "켜짐" : externalHubbot ? "따로 켠 허브봇을 씁니다" : "꺼짐";
  const hubbotEn = hubbotBin ? "on" : externalHubbot ? "using the one you run separately" : "off";
  const lan = host === "0.0.0.0" ? lanAddress() : null;
  say(
    `\n허브가 켜졌어요. 브라우저에서 아래 주소를 여세요.

  대시보드     ${localUrl}/dashboard${lan ? `\n  다른 기기    http://${lan}:${port}/dashboard` : ""}
  허브봇       ${hubbotKo}
  로그인       ${token ? `허브 토큰이 필요해요. ${existsSync(envFile) ? `${envFile} 파일의 CLAUDE_PEERS_HUB_TOKEN 값이에요.` : "CLAUDE_PEERS_HUB_TOKEN으로 정한 값이에요."}` : "필요 없어요 (이 컴퓨터에서만 열려요)"}

이 창을 닫거나 Ctrl+C를 누르면 허브가 꺼져요. 봇은 새 터미널 창에서 연결하세요.`,
    `\nYour hub is running. Open this address in your browser.

  Dashboard      ${localUrl}/dashboard${lan ? `\n  Other devices  http://${lan}:${port}/dashboard` : ""}
  HubBot         ${hubbotEn}
  Sign-in        ${token ? `needs your hub token: ${existsSync(envFile) ? `CLAUDE_PEERS_HUB_TOKEN in ${envFile}` : "the CLAUDE_PEERS_HUB_TOKEN you set"}` : "not needed (only this computer can open it)"}

Closing this window or pressing Ctrl+C stops the hub. Connect bots from a new terminal window.`,
  );
  if (clientEnvNote) {
    warn(
      `참고: ${clientEnvNote}에는 다른 허브 토큰이 들어 있어요. 이 컴퓨터의 봇을 이 허브에 연결하려면 그 파일을 고쳐 주세요.`,
      `Note: ${clientEnvNote} holds a different hub token. Update it to connect bots on this computer to this hub.`,
    );
  }
}

if (import.meta.main) await main();
