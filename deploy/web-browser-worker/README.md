# Isolated Rootless Podman Web Browser Worker Blueprint

> **WARNING — SEPARATE SECRET-LESS ISOLATED VM LAB ONLY (DO NOT RUN ON A1)**
> - **Rootless Podman `--internal` on A1 is NOT assumed safe by itself** (A1's `firewalld` marks Podman bridge subnets `10.88.0.0/16` & `10.89.0.0/24` as `trusted`, and containers share the A1 host kernel, loopback stack, and swap pool with live Hub services and secrets).
> - This blueprint is strictly for a **separate, secret-less isolated VM / disposable test environment** against synthetic servers — NEVER on A1.
> - Synthetic/mock tests (`WEB_WORKER_ENGINE_DRIVER=synthetic-test-only`, opt-in test harness ONLY — NEVER default!) verify adapter/supervisor/proxy/cancellation/policy contracts ONLY and do **NOT** certify real-environment `blood-browser` engine safety or act as a container/cgroup security boundary.
> - In OpenHubBot, `web_observe` is **disabled by default** (requires BOTH `HUBBOT_WEB_BROWSER_WORKER_URL` AND non-empty `HUBBOT_WEB_BROWSER_WORKER_TOKEN`), and existing A1 `broker/web_fetch.ts` stays untouched.

---

## Strict 3-Layer Secret-Less Isolated-VM Topology

The supervisor (`worker_supervisor.ts`) MUST **NEVER** run inside the same UID/PID/network namespace as the untrusted `blood-browser` child, and browser containers MUST NEVER use host `127.0.0.1` for `HTTP_PROXY`/`HTTPS_PROXY`. Instead, `run-isolated-podman.sh` builds a strict **3-layer topology**:

1. **Layer 1 — Controller / Supervisor (`worker_supervisor.ts` outside every browser container)**:
   - Runs in the dedicated isolated-VM controller UID/namespace (listening on `127.0.0.1:18090` or a dedicated controller interface — **NEVER** attached to `hubbot-web-internal`, so browser containers cannot reach the supervisor control port or `WORKER_TOKEN`).
   - Holds `WORKER_TOKEN` and uses **`PodmanPerJobContainerRunner`** (`WEB_WORKER_ENGINE_DRIVER=podman-blood-browser-v0.1.14`, default) to spawn a fresh ephemeral Layer-3 container per job.
2. **Layer 2 — Dual-Homed `egress-proxy` Container (`Containerfile.egress-proxy`)**:
   - Minimal unprivileged container (`USER 65534:65534`, `--read-only`, `--cap-drop=ALL`, `env -i` zero Hub secrets) running `broker/web_egress_proxy.ts`.
   - Bridges **`hubbot-web-internal`** (`egress-proxy:3128` with per-run random `WEB_EGRESS_PROXY_AUTH_TOKEN`, validated fail-closed with `podman network inspect --format '{{.Internal}}' == true`) **↔** **`hubbot-web-outbound`**.
3. **Layer 3 — Ephemeral Per-Job `blood-browser v0.1.14` Container (`Containerfile`)**:
   - Minimal secret-less single-job image (`USER 65534:65534`, pinned `v0.1.14` `/opt/blood-browser/blood-browser` + `NOTICES.txt` ONLY — **NO Bun, NO `worker_supervisor.ts`, NO `WORKER_TOKEN`, NO listening port**).
   - Spawned fresh per job by Layer 1 with exact `v0.1.14` CLI commands (`markdown <url>`, `links <url>`, `screenshot <url> -o /out/screenshot.png --format png`, all with `--block-private-networks`, `--timeout <ms>`, `--proxy <url>`, `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`):
     - Attached **ONLY** to `hubbot-web-internal` (`--dns=none` + `--add-host=egress-proxy:<proxy-internal-ip>` — zero outbound network, zero host loopback, zero supervisor reachability!).
     - Separate PID namespace, mount namespace, network namespace, and per-job cgroup: `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--user 65534:65534`, `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `-v <perJobOutDir>:/out:rw,Z`.
     - Destroyed on completion, cancel, wall TTL, or oversized output via `podman kill --signal SIGKILL <container>` + `podman rm -f <container>` + confirmed absence via `podman inspect` (killing the entire per-job cgroup including any `setsid()`-escaped descendants; fails closed to `quarantined` if `podman inspect` still reports the container present!).

---

## Isolated VM Lab Usage (Non-Production)

```bash
# Dry-run verification (no containers started; still validates non-internal network fail-closed):
HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1 \
  ./deploy/web-browser-worker/run-isolated-podman.sh --dry-run

# Run ONLY inside a separate, secret-less isolated linux/arm64 VM (NEVER on A1):
export HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1
export WEB_EGRESS_PROXY_BLOCKED_IPS="<vm-or-hub-public-ip>"
export WEB_EGRESS_PROXY_BLOCKED_HOSTS="<vm-or-hub-public-hostname>"

chmod +x deploy/web-browser-worker/run-isolated-podman.sh
./deploy/web-browser-worker/run-isolated-podman.sh
```

## Teardown

```bash
podman rm -f $(podman ps -aq --filter "name=^hubbot-web-job-") egress-proxy 2>/dev/null || true
podman network rm hubbot-web-internal hubbot-web-outbound 2>/dev/null || true
```
