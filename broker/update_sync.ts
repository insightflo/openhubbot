// App & server mutual update sync: GET /api/version status and the opt-in
// POST /api/system/update self-update. Owns the latest-release cache and the
// in-flight update flag; no DB or SSE access.

import { existsSync } from "node:fs";
import type { scrubVaultEnv as ScrubVaultEnv } from "./vault";

// --- App & Server Mutual Update Sync (GET /api/version + opt-in POST /api/system/update) ---

interface LatestReleaseInfo {
  version: string;
  tag: string;
  html_url: string;
  apk_url: string | null;
  published_at: string | null;
  notes: string;
}

const RELEASE_CACHE_TTL_MS = 6 * 3_600_000;

export function normalizeSemver(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const cleaned = raw.trim().replace(/^v/i, "").split("+")[0].split("-")[0];
  if (!/^\d+(?:\.\d+){1,2}$/.test(cleaned)) return null;
  const parts = cleaned.split(".").map((n) => Number(n));
  while (parts.length < 3) parts.push(0);
  return parts.slice(0, 3).join(".");
}

export function compareSemver(a: string | null | undefined, b: string | null | undefined): number {
  const na = normalizeSemver(a);
  const nb = normalizeSemver(b);
  if (!na || !nb) return 0;
  const pa = na.split(".").map(Number);
  const pb = nb.split(".").map(Number);
  for (let i = 0; i < 3; i++) {
    if (pa[i] !== pb[i]) return pa[i] > pb[i] ? 1 : -1;
  }
  return 0;
}

export interface UpdateSyncDeps {
  hubVersion: string;
  /** Re-read after an update so the response reports the on-disk version. */
  readHubVersion: () => string;
  updateRepo: string;
  /** Working tree for the default `git pull` (the broker entrypoint's directory). */
  repoDir: string;
  scrubVaultEnv: typeof ScrubVaultEnv;
}

export function createUpdateSyncModule(deps: UpdateSyncDeps) {
  const { hubVersion: HUB_VERSION, readHubVersion, updateRepo: UPDATE_REPO, repoDir, scrubVaultEnv } = deps;

  let releaseCache: { checkedAt: number; release: LatestReleaseInfo | null; error: string | null } | null = null;
  let systemUpdateInFlight = false;

  function detectDeployMode(): "docker" | "paas" | "systemd" | "local" {
    if (process.env.RENDER || process.env.RAILWAY_ENVIRONMENT || process.env.FLY_APP_NAME || process.env.ZEABUR || process.env.KOYEB_APP_NAME) {
      return "paas";
    }
    if (process.env.DOCKER === "1" || existsSync("/.dockerenv")) return "docker";
    if (process.env.INVOCATION_ID) return "systemd";
    return "local";
  }

  function defaultUpdateCommand(mode: "docker" | "paas" | "systemd" | "local"): string {
    switch (mode) {
      case "docker":
        return `docker pull ghcr.io/${UPDATE_REPO}:latest && docker compose up -d`;
      case "paas":
        return "클라우드 대시보드(Render / Railway / Zeabur / Koyeb)에서 Redeploy를 실행하세요.";
      case "systemd":
        return "git pull --ff-only && sudo systemctl restart claude-peers-broker";
      default:
        return "git pull --ff-only && bun broker.remote-hub.ts";
    }
  }

  async function fetchLatestReleaseViaRedirect(): Promise<LatestReleaseInfo | null> {
    try {
      const webUrl = `https://github.com/${UPDATE_REPO}/releases/latest`;
      const resp = await fetch(webUrl, {
        method: "HEAD",
        redirect: "manual",
        signal: AbortSignal.timeout(8_000),
        headers: { "User-Agent": `peers-bridge-hub/${HUB_VERSION}` },
      });
      const loc = (resp.headers.get("location") ?? "").trim();
      const match = /\/releases\/tag\/([^/?#]+)/i.exec(loc);
      if (!match) return null;
      const tag = decodeURIComponent(match[1]).trim();
      const ver = normalizeSemver(tag) ?? tag.replace(/^v/i, "");
      if (!tag || !ver) return null;
      return {
        version: ver,
        tag,
        html_url: `https://github.com/${UPDATE_REPO}/releases/tag/${encodeURIComponent(tag)}`,
        apk_url: `https://github.com/${UPDATE_REPO}/releases/download/${encodeURIComponent(tag)}/peers-bridge-android.apk`,
        published_at: null,
        notes: "",
      };
    } catch {
      return null;
    }
  }

  async function fetchLatestRelease(forceRefresh = false): Promise<{ checkedAt: number; release: LatestReleaseInfo | null; error: string | null }> {
    const now = Date.now();
    if (!forceRefresh && releaseCache && now - releaseCache.checkedAt < RELEASE_CACHE_TTL_MS) {
      return releaseCache;
    }
    const customApiUrl = (process.env.CLAUDE_PEERS_RELEASES_API_URL ?? "").trim();
    const apiUrl = customApiUrl || `https://api.github.com/repos/${UPDATE_REPO}/releases/latest`;
    try {
      const headers: Record<string, string> = {
        "Accept": "application/vnd.github+json",
        "User-Agent": `peers-bridge-hub/${HUB_VERSION}`,
      };
      const ghToken = (process.env.GITHUB_TOKEN ?? process.env.GH_TOKEN ?? "").trim();
      if (ghToken) headers["Authorization"] = `Bearer ${ghToken}`;
      const resp = await fetch(apiUrl, { signal: AbortSignal.timeout(8_000), headers });
      if (resp.status === 404) {
        releaseCache = { checkedAt: now, release: null, error: "no_releases_yet" };
        return releaseCache;
      }
      if (!resp.ok) {
        // Unauthenticated api.github.com calls from cloud IPs frequently hit the
        // 60 req/hr rate limit (HTTP 403/429). Fall back to github.com/releases/latest
        // redirect lookup which has no REST API rate limit.
        if (!customApiUrl) {
          const fallback = await fetchLatestReleaseViaRedirect();
          if (fallback) {
            releaseCache = { checkedAt: now, release: fallback, error: null };
            return releaseCache;
          }
        }
        releaseCache = { checkedAt: now, release: null, error: `github_http_${resp.status}` };
        return releaseCache;
      }
      const data = await resp.json() as Record<string, unknown>;
      const tag = typeof data.tag_name === "string" ? data.tag_name.trim() : "";
      const ver = normalizeSemver(tag) ?? tag.replace(/^v/i, "");
      const assets = Array.isArray(data.assets) ? data.assets as Array<Record<string, unknown>> : [];
      const apkAsset = assets.find((a) => {
        const name = typeof a?.name === "string" ? a.name.toLowerCase() : "";
        return name.endsWith(".apk");
      });
      const apkUrl = typeof apkAsset?.browser_download_url === "string"
        ? apkAsset.browser_download_url
        : (tag ? `https://github.com/${UPDATE_REPO}/releases/download/${encodeURIComponent(tag)}/peers-bridge-android.apk` : null);
      const htmlUrl = typeof data.html_url === "string"
        ? data.html_url
        : `https://github.com/${UPDATE_REPO}/releases/latest`;
      const notes = typeof data.body === "string" ? data.body.trim().slice(0, 1200) : "";
      const release: LatestReleaseInfo = {
        version: ver || HUB_VERSION,
        tag: tag || `v${HUB_VERSION}`,
        html_url: htmlUrl,
        apk_url: apkUrl,
        published_at: typeof data.published_at === "string" ? data.published_at : null,
        notes,
      };
      releaseCache = { checkedAt: now, release, error: null };
      return releaseCache;
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      releaseCache = { checkedAt: now, release: null, error: msg.slice(0, 160) };
      return releaseCache;
    }
  }

  async function getVersionStatus(rawAppVersion: string | null, forceRefresh = false): Promise<Record<string, unknown>> {
    const deployMode = detectDeployMode();
    const selfUpdateEnabled = process.env.CLAUDE_PEERS_ALLOW_SELF_UPDATE === "1";
    const appVersion = rawAppVersion ? rawAppVersion.trim().replace(/^v/i, "") : null;
    const cached = await fetchLatestRelease(forceRefresh);
    const latest = cached.release;

    const serverUpdateAvailable = Boolean(latest && compareSemver(latest.version, HUB_VERSION) > 0);
    // Compare the mobile app strictly against the latest GitHub Release rather
    // than the server version so app and server releases remain decoupled.
    const appUpdateAvailable = Boolean(appVersion && latest && compareSemver(latest.version, appVersion) > 0);
    const versionMismatch = false;
    const updateAvailable = serverUpdateAvailable || appUpdateAvailable;

    return {
      server_version: HUB_VERSION,
      app_version: appVersion,
      repo: UPDATE_REPO,
      latest_release: latest,
      checked_at: new Date(cached.checkedAt).toISOString(),
      check_error: cached.error,
      server_update_available: serverUpdateAvailable,
      app_update_available: appUpdateAvailable,
      version_mismatch: versionMismatch,
      update_available: updateAvailable,
      deploy_mode: deployMode,
      self_update_enabled: selfUpdateEnabled,
      update_command: defaultUpdateCommand(deployMode),
      updating: systemUpdateInFlight,
    };
  }

  async function handleSystemUpdate(): Promise<Response> {
    const deployMode = detectDeployMode();
    const updateCommand = defaultUpdateCommand(deployMode);
    if (process.env.CLAUDE_PEERS_ALLOW_SELF_UPDATE !== "1") {
      return Response.json({
        ok: false,
        error: "self_update_disabled",
        deploy_mode: deployMode,
        message: "셀프 업데이트가 비활성화되어 있습니다 (서버 환경변수 CLAUDE_PEERS_ALLOW_SELF_UPDATE=1 설정 시 활성화).",
        update_command: updateCommand,
      }, { status: 403 });
    }
    if (systemUpdateInFlight) {
      return Response.json({
        ok: false,
        error: "update_in_progress",
        message: "이미 서버 업데이트가 진행 중입니다.",
      }, { status: 409 });
    }
    systemUpdateInFlight = true;
    try {
      const customCmd = (process.env.CLAUDE_PEERS_SELF_UPDATE_CMD ?? "").trim();
      const argv = customCmd
        ? ["/bin/sh", "-lc", customCmd]
        : ["git", "-C", repoDir, "pull", "--ff-only"];
      const proc = Bun.spawn(argv, { stdout: "pipe", stderr: "pipe", env: scrubVaultEnv(process.env) });
      const timer = setTimeout(() => { try { proc.kill(); } catch {} }, 60_000);
      const [exitCode, stdoutTxt, stderrTxt] = await Promise.all([
        proc.exited,
        new Response(proc.stdout).text().catch(() => ""),
        new Response(proc.stderr).text().catch(() => ""),
      ]);
      clearTimeout(timer);
      const output = `${stdoutTxt}\n${stderrTxt}`.trim().slice(0, 800);
      if (exitCode !== 0) {
        return Response.json({
          ok: false,
          error: "update_failed",
          exit_code: exitCode,
          message: "서버 업데이트 명령이 실패했습니다.",
          output,
          update_command: updateCommand,
        }, { status: 500 });
      }
      releaseCache = null;
      const willRestart = !customCmd && deployMode === "systemd";
      if (willRestart) {
        setTimeout(() => { process.exit(0); }, 800);
      }
      return Response.json({
        ok: true,
        status: willRestart ? "restarting" : "updated",
        message: willRestart
          ? "업데이트를 완료했습니다. 서비스가 몇 초 내 자동 재시작됩니다."
          : "업데이트 명령을 완료했습니다.",
        output: output || "ok",
        server_version: readHubVersion(),
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      return Response.json({
        ok: false,
        error: "update_exception",
        message: msg.slice(0, 240),
        update_command: updateCommand,
      }, { status: 500 });
    } finally {
      systemUpdateInFlight = false;
    }
  }

  return { getVersionStatus, handleSystemUpdate };
}
