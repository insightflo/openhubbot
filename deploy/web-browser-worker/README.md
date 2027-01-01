# Isolated Rootless Podman Web Browser Worker Blueprint

> **WARNING — SEPARATE SECRET-LESS ISOLATED VM LAB ONLY (DO NOT RUN ON A1)**
> - **Rootless Podman `--internal` on A1 is NOT assumed safe by itself** (A1's `firewalld` marks Podman bridge subnets `10.88.0.0/16` & `10.89.0.0/24` as `trusted`, and containers share the A1 host kernel, loopback stack, and swap pool with live Hub services and secrets).
> - This blueprint is strictly for a **separate, secret-less isolated VM / disposable test environment** against synthetic servers — NEVER on A1.
> - Synthetic/mock tests in this repository verify adapter/supervisor/proxy/cancellation/policy contracts ONLY and do **NOT** certify real-environment `blood-browser` engine safety until isolated-VM real-engine tests pass.
> - In OpenHubBot, `web_observe` is **disabled by default** (requires BOTH `HUBBOT_WEB_BROWSER_WORKER_URL` AND non-empty `HUBBOT_WEB_BROWSER_WORKER_TOKEN`), and existing A1 `broker/web_fetch.ts` stays untouched.

---

## Dual-Network Secret-Less VM Topology

The browser container MUST NOT use host `127.0.0.1` for `HTTP_PROXY`/`HTTPS_PROXY` (inside an `--internal` container namespace, `127.0.0.1` points to the container's own loopback, not the host!). Instead, `run-isolated-podman.sh` builds a strict dual-network topology:

1. **`hubbot-web-internal` (`--internal` ONLY, fail-closed validation)**:
   - Created with `podman network create --internal hubbot-web-internal`.
   - If `hubbot-web-internal` already exists, `run-isolated-podman.sh` inspects `podman network inspect --format '{{.Internal}}'` and **exits non-zero (fail-closed)** if `Internal != true`.
2. **`egress-proxy` container (`Containerfile.egress-proxy`)**:
   - Minimal unprivileged container (`USER 65534:65534`, `--read-only`, `--cap-drop=ALL`, `env -i` zero Hub secrets) running `broker/web_egress_proxy.ts`.
   - Attached to **BOTH** `hubbot-web-internal` (private endpoint `egress-proxy:3128` with per-run random `WEB_EGRESS_PROXY_AUTH_TOKEN`) **AND** `hubbot-web-outbound`.
3. **Browser Worker Supervisor container (`Containerfile`, `worker_supervisor.ts`)**:
   - Runs `deploy/web-browser-worker/worker_supervisor.ts` (`/health`, `/v1/observe`, `/v1/jobs/:id/cancel`) with pinned `v0.1.14` `blood-browser` binary available at `/opt/blood-browser/blood-browser`.
   - Attached **ONLY** to `hubbot-web-internal` (`--network hubbot-web-internal:alias=web-worker`), **ZERO** outbound network, **ZERO** host network, **`--dns=none`** + `--add-host=egress-proxy:<internal-ip>` so the browser namespace has ZERO external DNS and can connect ONLY to `egress-proxy:3128` (`NO_PROXY=""`).
   - Hard caps: `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1`, `--user 65534:65534`.
   - Per-job child process isolation: each `/v1/observe` job spawns a detached process group (`env -i` minimal env, zero `WORKER_TOKEN` or Hub secrets, ephemeral temp `HOME`/`TMPDIR`) with hard wall TTL and `SIGKILL` process-group termination + confirmed exit on `/v1/jobs/:id/cancel`.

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
podman rm -f hubbot-web-worker-lab egress-proxy 2>/dev/null || true
podman network rm hubbot-web-internal hubbot-web-outbound 2>/dev/null || true
```
