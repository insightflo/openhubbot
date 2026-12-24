// Wake-on-Message & Cooldown Auto-Retry: SSH / HTTP wake hooks for sleeping
// hosts. Owns the in-flight set, cooldown retry timers, and notice throttle.
// Runtime dependencies (SQLite handle and broker.remote-hub.ts helpers) are
// injected via WakeHooksDeps so this module never imports the broker directly.

import type { Database } from "bun:sqlite";

import { RequestValidationError, assertPublicHttpUrl } from "./link_preview";
import type { scrubVaultEnv as ScrubVaultEnv } from "./vault";

// Structural subsets of broker.remote-hub.ts shapes used by this module.
type Controller = ReadableStreamDefaultController<Uint8Array>;
type MessageRow = { id: number; from_id: string; room_id?: string | null };
type PeerWithAlias = {
  id: string;
  alias?: string | null;
  role?: string | null;
  status?: string;
  host_id?: string | null;
};

export interface WakeHooksDeps {
  db: Database;
  getPeer: (id: string) => PeerWithAlias | null;
  resolvePeer: (address: string) => PeerWithAlias | null;
  PeerNotFoundError: new (message: string) => Error;
  scrubVaultEnv: typeof ScrubVaultEnv;
  setPeerActivity: (peerId: string, state: "waiting", detail: string) => unknown;
  broadcastSnapshot: () => void;
  insertMessageRow: (
    fromId: string,
    toId: string,
    text: string,
    fromAlias: string | null,
    fromKind: string,
    attachments: never[],
    roomId: string | null,
    replyToId: number | null,
  ) => number;
  selectMessageById: { get(id: number): unknown };
  toMessage: (row: any) => unknown;
  emitDelta: (name: string, data: unknown) => unknown;
  dashboardSubscribers: Set<Controller>;
  push: (controller: Controller, data: string) => boolean;
  event: (name: string, data: unknown) => string;
}

// --- Wake-on-Message & Cooldown Auto-Retry (SSH / HTTP wake hooks for sleeping hosts) ---

interface PeerWakeHookRow {
  peer_id: string;
  kind: string;
  target: string;
  command: string;
  cooldown_until: string | null;
  last_attempt_at: string | null;
  last_status: string;
  last_detail: string;
  updated_at: string;
}

export function createWakeHooksModule(deps: WakeHooksDeps) {
  const {
    db,
    getPeer,
    resolvePeer,
    PeerNotFoundError,
    scrubVaultEnv,
    setPeerActivity,
    broadcastSnapshot,
    insertMessageRow,
    selectMessageById,
    toMessage,
    emitDelta,
    dashboardSubscribers,
    push,
    event,
  } = deps;

  const wakeInFlight = new Set<string>();
  const wakeRetryTimers = new Map<string, ReturnType<typeof setTimeout>>();
  const wakeNoticeSentAt = new Map<string, number>();
  const WAKE_MIN_INTERVAL_MS = 45_000;
  const WAKE_NOTICE_COOLDOWN_MS = 5 * 60_000;
  const SSH_TARGET_RE = /^([A-Za-z0-9._-]{1,128})@([A-Za-z0-9.-]{1,253})(?::(\d{1,5}))?$/;

  function getWakeHook(peerId: string): PeerWakeHookRow | null {
    return db.query(
      `SELECT peer_id, kind, target, command, cooldown_until, last_attempt_at, last_status, last_detail, updated_at
     FROM peer_wake_hooks WHERE peer_id = ?`,
    ).get(peerId) as PeerWakeHookRow | null;
  }

  function resolveWakeHookForPeer(peer: PeerWithAlias): PeerWakeHookRow | null {
    const direct = getWakeHook(peer.id);
    if (direct) return direct;
    if (peer.host_id && peer.host_id !== peer.id) {
      return getWakeHook(peer.host_id);
    }
    return null;
  }

  function publicWakeHook(peerId: string): Record<string, unknown> {
    const peer = resolvePeer(peerId);
    const row = peer ? resolveWakeHookForPeer(peer) : getWakeHook(peerId);
    if (!row) return { configured: false, peer_id: peer?.id ?? peerId };
    const inheritedFrom = peer && row.peer_id !== peer.id ? row.peer_id : null;
    return {
      configured: true,
      peer_id: peer?.id ?? row.peer_id,
      hook_peer_id: row.peer_id,
      inherited_from: inheritedFrom,
      kind: row.kind,
      has_target: row.target.length > 0,
      cooldown_until: row.cooldown_until,
      last_attempt_at: row.last_attempt_at,
      last_status: row.last_status,
      last_detail: row.last_detail,
      updated_at: row.updated_at,
    };
  }

  async function saveWakeHook(peerId: string, body: Record<string, unknown>): Promise<Record<string, unknown>> {
    const peer = resolvePeer(peerId);
    if (!peer) throw new PeerNotFoundError(`Peer ${peerId} not found`);
    const kind = (typeof body.kind === "string" ? body.kind.trim().toLowerCase() : "ssh");
    if (kind !== "ssh" && kind !== "http") {
      throw new RequestValidationError("kind must be 'ssh' or 'http'");
    }
    const target = typeof body.target === "string" ? body.target.trim() : "";
    if (!target) throw new RequestValidationError("target is required");
    if (kind === "ssh") {
      const m = SSH_TARGET_RE.exec(target);
      if (!m) throw new RequestValidationError("SSH target must match user@host or user@host:port");
      if (m[3]) {
        const port = Number(m[3]);
        if (!Number.isInteger(port) || port < 1 || port > 65535) {
          throw new RequestValidationError("Invalid SSH port");
        }
      }
    } else {
      if (process.env.CLAUDE_PEERS_ALLOW_LOCAL_WAKE === "1") {
        try {
          const u = new URL(target);
          if (u.protocol !== "http:" && u.protocol !== "https:") throw new Error("proto");
        } catch {
          throw new RequestValidationError("Invalid HTTP wake URL");
        }
      } else {
        await assertPublicHttpUrl(target);
      }
    }
    const command = typeof body.command === "string" && body.command.trim() ? body.command.trim().slice(0, 120) : "true";
    if (kind === "ssh" && !/^[A-Za-z0-9_./ -]{1,120}$/.test(command)) {
      throw new RequestValidationError("SSH wake command contains disallowed characters");
    }
    const now = new Date().toISOString();
    db.run(
      `INSERT INTO peer_wake_hooks (peer_id, kind, target, command, cooldown_until, last_attempt_at, last_status, last_detail, updated_at)
     VALUES (?, ?, ?, ?, NULL, NULL, '', '', ?)
     ON CONFLICT(peer_id) DO UPDATE SET kind = excluded.kind, target = excluded.target, command = excluded.command, updated_at = excluded.updated_at`,
      [peer.id, kind, target, command, now],
    );
    return publicWakeHook(peer.id);
  }

  function deleteWakeHook(peerId: string): { ok: true } {
    const peer = resolvePeer(peerId);
    const id = peer?.id ?? peerId;
    const existingTimer = wakeRetryTimers.get(id);
    if (existingTimer) {
      clearTimeout(existingTimer);
      wakeRetryTimers.delete(id);
    }
    db.run("DELETE FROM peer_wake_hooks WHERE peer_id = ?", [id]);
    return { ok: true };
  }

  function parseCooldownIso(text: string): string | null {
    const m = /(?:wake again at|retry(?:\s+after|\s+at)?|until)\s+(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))/i.exec(text);
    if (!m) return null;
    const ms = Date.parse(m[1]);
    if (!Number.isFinite(ms)) return null;
    return new Date(ms).toISOString();
  }

  function formatKstShort(iso: string): string {
    try {
      return new Intl.DateTimeFormat("ko-KR", {
        timeZone: "Asia/Seoul",
        month: "numeric",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(new Date(iso)) + " KST";
    } catch {
      return iso;
    }
  }

  function scheduleWakeRetry(hookPeerId: string, cooldownIso: string) {
    const prev = wakeRetryTimers.get(hookPeerId);
    if (prev) clearTimeout(prev);
    const delayMs = Math.max(5_000, Date.parse(cooldownIso) - Date.now() + 10_000);
    // Cap single timer at 24h for safety.
    if (!Number.isFinite(delayMs) || delayMs > 24 * 3_600_000) return;
    const timer = setTimeout(() => {
      wakeRetryTimers.delete(hookPeerId);
      const hook = getWakeHook(hookPeerId);
      const hostPeer = getPeer(hookPeerId);
      if (!hook || !hostPeer || hostPeer.status === "online") return;
      void executeWakeHook(hook, { notifyRoomId: null, replyToHumanId: null });
    }, delayMs);
    wakeRetryTimers.set(hookPeerId, timer);
  }

  function postWakeStatusNotice(senderPeer: PeerWithAlias, humanId: string, roomId: string | null, text: string) {
    const noticeKey = `${senderPeer.host_id ?? senderPeer.id}:${roomId ?? humanId}`;
    const lastNotice = wakeNoticeSentAt.get(noticeKey) ?? 0;
    if (Date.now() - lastNotice < WAKE_NOTICE_COOLDOWN_MS) return;
    wakeNoticeSentAt.set(noticeKey, Date.now());
    const id = insertMessageRow(senderPeer.id, humanId, text, senderPeer.alias ?? senderPeer.id, "system", [], roomId, null);
    const row = selectMessageById.get(id) as MessageRow | null;
    const message = row ? toMessage(row) : null;
    emitDelta("message", message);
    if (dashboardSubscribers.size) {
      for (const controller of dashboardSubscribers) push(controller, event("message", message));
    }
    broadcastSnapshot();
  }

  async function executeWakeHook(
    hook: PeerWakeHookRow,
    opts: { notifyRoomId: string | null; replyToHumanId: string | null; noticeFromPeer?: PeerWithAlias | null },
  ): Promise<{ ok: boolean; status: string; cooldown_until: string | null; detail: string }> {
    const hostPeer = getPeer(hook.peer_id);
    const hostLabel = hostPeer?.alias ?? hook.peer_id;
    if (wakeInFlight.has(hook.peer_id)) {
      return { ok: true, status: "waking", cooldown_until: hook.cooldown_until, detail: "Wake already in progress" };
    }
    wakeInFlight.add(hook.peer_id);
    const now = new Date().toISOString();
    db.run(
      "UPDATE peer_wake_hooks SET last_attempt_at = ?, last_status = 'waking', last_detail = '깨우는 중…', updated_at = ? WHERE peer_id = ?",
      [now, now, hook.peer_id],
    );
    setPeerActivity(hook.peer_id, "waiting", "깨우는 중…");
    broadcastSnapshot();

    try {
      let ok = false;
      let output = "";
      if (hook.kind === "ssh") {
        const m = SSH_TARGET_RE.exec(hook.target);
        if (!m) throw new Error("Invalid SSH target");
        const userHost = `${m[1]}@${m[2]}`;
        const port = m[3] || "22";
        const proc = Bun.spawn([
          "ssh",
          "-o", "BatchMode=yes",
          "-o", "ConnectTimeout=12",
          "-o", "StrictHostKeyChecking=accept-new",
          "-o", "UserKnownHostsFile=/dev/null",
          "-p", port,
          userHost,
          hook.command || "true",
        ], { stdout: "pipe", stderr: "pipe", env: scrubVaultEnv(process.env) });
        const timer = setTimeout(() => { try { proc.kill(); } catch {} }, 18_000);
        const [exitCode, stdoutTxt, stderrTxt] = await Promise.all([
          proc.exited,
          new Response(proc.stdout).text().catch(() => ""),
          new Response(proc.stderr).text().catch(() => ""),
        ]);
        clearTimeout(timer);
        ok = exitCode === 0;
        output = `${stderrTxt}\n${stdoutTxt}`.trim().slice(0, 400);
      } else {
        const resp = await fetch(hook.target, {
          method: "POST",
          signal: AbortSignal.timeout(15_000),
          headers: { "Content-Type": "application/json", "User-Agent": "peers-bridge-hub/1.0" },
          body: JSON.stringify({ event: "wake", peer_id: hook.peer_id, alias: hostLabel }),
        });
        ok = resp.ok;
        output = (await resp.text().catch(() => "")).trim().slice(0, 400);
        if (!output) output = `HTTP ${resp.status}`;
      }

      const doneAt = new Date().toISOString();
      if (ok) {
        db.run(
          "UPDATE peer_wake_hooks SET cooldown_until = NULL, last_status = 'ok', last_detail = '깨움 완료 · 브릿지 재접속 대기 중', updated_at = ? WHERE peer_id = ?",
          [doneAt, hook.peer_id],
        );
        setPeerActivity(hook.peer_id, "waiting", "깨움 완료 · 재접속 대기 중");
        broadcastSnapshot();
        return { ok: true, status: "ok", cooldown_until: null, detail: "Wake signal succeeded" };
      }

      const cooldownIso = parseCooldownIso(output);
      if (cooldownIso && Date.parse(cooldownIso) > Date.now()) {
        const kst = formatKstShort(cooldownIso);
        const detail = `쿨다운 중 (${kst} 자동 깨움 예약됨)`;
        db.run(
          "UPDATE peer_wake_hooks SET cooldown_until = ?, last_status = 'cooldown', last_detail = ?, updated_at = ? WHERE peer_id = ?",
          [cooldownIso, detail, doneAt, hook.peer_id],
        );
        setPeerActivity(hook.peer_id, "waiting", detail);
        scheduleWakeRetry(hook.peer_id, cooldownIso);
        const noticeSender = opts.noticeFromPeer ?? hostPeer;
        if (noticeSender && opts.replyToHumanId) {
          postWakeStatusNotice(
            noticeSender,
            opts.replyToHumanId,
            opts.notifyRoomId,
            `⏳ ${hostLabel} 샌드박스가 무료 플랜 유휴 쿨다운 중입니다. ${kst}에 자동으로 다시 깨워 밀린 메시지를 전달할게요.`,
          );
        }
        broadcastSnapshot();
        return { ok: false, status: "cooldown", cooldown_until: cooldownIso, detail };
      }

      const errDetail = output || "Wake failed";
      db.run(
        "UPDATE peer_wake_hooks SET last_status = 'error', last_detail = ?, updated_at = ? WHERE peer_id = ?",
        [errDetail.slice(0, 240), doneAt, hook.peer_id],
      );
      setPeerActivity(hook.peer_id, "waiting", "깨우기 실패");
      broadcastSnapshot();
      return { ok: false, status: "error", cooldown_until: null, detail: errDetail.slice(0, 240) };
    } catch (err) {
      const doneAt = new Date().toISOString();
      const msg = err instanceof Error ? err.message : String(err);
      db.run(
        "UPDATE peer_wake_hooks SET last_status = 'error', last_detail = ?, updated_at = ? WHERE peer_id = ?",
        [msg.slice(0, 240), doneAt, hook.peer_id],
      );
      broadcastSnapshot();
      return { ok: false, status: "error", cooldown_until: null, detail: msg };
    } finally {
      wakeInFlight.delete(hook.peer_id);
    }
  }

  async function maybeWakePeerOnMessage(target: PeerWithAlias, messageId: number): Promise<void> {
    const hook = resolveWakeHookForPeer(target);
    if (!hook) return;
    const hostPeer = getPeer(hook.peer_id);
    if (hostPeer && hostPeer.status === "online") return;

    const msgRow = selectMessageById.get(messageId) as MessageRow | null;
    const senderPeer = msgRow ? getPeer(msgRow.from_id) : null;
    const humanSenderId = (senderPeer && (senderPeer.role ?? "").toLowerCase() === "human") ? senderPeer.id : null;
    const roomId = msgRow?.room_id ?? `direct:${target.id}`;

    // If still inside a known cooldown window, ensure retry timer is scheduled and notify once.
    if (hook.cooldown_until && Date.parse(hook.cooldown_until) > Date.now()) {
      scheduleWakeRetry(hook.peer_id, hook.cooldown_until);
      if (humanSenderId) {
        const kst = formatKstShort(hook.cooldown_until);
        postWakeStatusNotice(
          target,
          humanSenderId,
          roomId,
          `⏳ ${hostPeer?.alias ?? hook.peer_id} 쿨다운 중입니다. ${kst}에 자동으로 깨워 밀린 메시지를 전달할게요.`,
        );
      }
      return;
    }

    const lastMs = hook.last_attempt_at ? Date.parse(hook.last_attempt_at) : 0;
    if (wakeInFlight.has(hook.peer_id) || (Number.isFinite(lastMs) && Date.now() - lastMs < WAKE_MIN_INTERVAL_MS)) {
      return;
    }
    await executeWakeHook(hook, { notifyRoomId: roomId, replyToHumanId: humanSenderId, noticeFromPeer: target });
  }

  function restorePendingWakeTimers() {
    const rows = db.query("SELECT * FROM peer_wake_hooks WHERE cooldown_until IS NOT NULL").all() as PeerWakeHookRow[];
    const now = Date.now();
    for (const row of rows) {
      if (row.cooldown_until && Date.parse(row.cooldown_until) > now) {
        scheduleWakeRetry(row.peer_id, row.cooldown_until);
      }
    }
  }

  return {
    wakeRetryTimers,
    getWakeHook,
    resolveWakeHookForPeer,
    publicWakeHook,
    saveWakeHook,
    deleteWakeHook,
    executeWakeHook,
    maybeWakePeerOnMessage,
    restorePendingWakeTimers,
  };
}
