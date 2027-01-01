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
   - Holds `WORKER_TOKEN` and uses **`PodmanPerJobContainerRunner`** (`WEB_WORKER_ENGINE_DRIVER=podman-blood-browser-v0.1.14`, default, `maxConcurrentJobs = 1` by default so at most ONE job container + `egress-proxy` ever share `hubbot-web-internal`, preventing sibling-worker lateral movement) to spawn a fresh ephemeral Layer-3 container per job. Pre-validates literal private/loopback/IMDS/reserved IPs & local/internal hostnames (`422 private_address_blocked`, zero container spawns).
2. **Layer 2 — Dual-Homed `egress-proxy` Container (`Containerfile.egress-proxy`)**:
   - Minimal unprivileged container (`USER 65534:65534`, `--read-only`, `--cap-drop=ALL`, `env -i` zero Hub secrets) running `broker/web_egress_proxy.ts`.
   - Bridges **`hubbot-web-internal`** (`egress-proxy:3128` with per-run random `WEB_EGRESS_PROXY_AUTH_TOKEN`, validated fail-closed with `podman network inspect --format '{{.Internal}}' == true`) **↔** **`hubbot-web-outbound`**.
3. **Layer 3 — Ephemeral Per-Job `blood-browser v0.1.14` Container (`Containerfile`)**:
   - Minimal secret-less single-job image (`USER 65534:65534`, pinned `v0.1.14` `/opt/blood-browser/blood-browser` + `NOTICES.txt` ONLY — **NO Bun, NO `worker_supervisor.ts`, NO `WORKER_TOKEN`, NO listening port**).
   - Spawned fresh per job by Layer 1 with exact `v0.1.14` CLI commands (`markdown <url> --json`, `links <url> --json`, `screenshot <url> -o /out/screenshot.json --format png --json`, all with `--block-private-networks` ALWAYS enabled, `--allow-origin <target.origin>` enforcing a strict single-origin POC boundary where cross-origin redirects/subresources are blocked, `--timeout <ms>`, `--proxy <url>`, `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`):
     - Attached **ONLY** to `hubbot-web-internal` (`--dns=none` + `--add-host=egress-proxy:<proxy-internal-ip>` — zero outbound network, zero host loopback, zero supervisor reachability!).
     - **Constrained single-host public-IP pin (`HUBBOT_WEB_CONSTRAINED_HOST_PIN` / `constrainedHostPinResolver`)**: Because `blood-browser v0.1.14` (`pkg/netio/conn.blood:132, 207-216`) performs an `.AskTarget` public-IP check before dialing `--proxy` whenever `--block-private-networks` is enabled, Layer 1 preserves `--block-private-networks`, `--allow-origin`, and `--dns=none` and injects ONLY `--add-host=<target_host>:<verified_public_ip>` for an exact matching target domain whose IP passes strict `isStrictlyPublicIp()` (in disposable synthetic smoke: `synth.example=198.51.101.1`, proven `ENETUNREACH` on `--internal`; in a future isolated non-synthetic VM: external pre-resolver resolves ONLY the target hostname once outside the container, verifies every IP is strictly public & non-Hub, and pins that single IP).
     - Separate PID namespace, mount namespace, network namespace, and per-job cgroup: `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--user 65534:65534`, `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `-v <perJobOutDir>:/out:rw,Z` (host dir stays `0700`; under rootless Podman, `screenshot` mode adds `--userns=keep-id:uid=65534,gid=65534` so container UID/GID `65534:65534` writes a host-readable `/out/screenshot.json` without weakening `0700`, while `markdown`/`links` omit `--userns=keep-id` to stay fast), plus `--label hubbot.web_worker=1 --label hubbot.job_id=<jobId> --label hubbot.job_session_id=<sessionId> --cidfile <perJobMetaDir>/container.cid` (strictly outside `/out` so the browser container cannot tamper with it).
     - **Strict HTTP status enforcement across ALL 3 modes (`extract_text`, `extract_links`, AND `screenshot`)**: Every mode uses `--json` (including `screenshot -o /out/screenshot.json --format png --json`) and `worker_supervisor.ts` enforces integer `status` in `200..=299` BEFORE trusting any body/links/PNG: `status === 403` ALWAYS fails closed with HTTP `422` (`ok: false`, `error: "private_address_blocked"`, `upstream_status: 403`, zero body-string unblock bypass), and any other non-2xx or missing status ALWAYS fails closed with HTTP `502` (`ok: false`, `error: "upstream_http_error"`). `egress-proxy` also stamps `proxy: "openhubbot-web-egress-proxy"` and `X-OpenHubBot-Egress-Denied: <code>` for audit clarity.
     - Destroyed on completion, error, cancel, wall TTL, or oversized output via `podman kill --signal SIGKILL <container>` + `podman rm -f <container>` + explicit absence proof via `confirmPodmanContainerAbsent` (`podman container exists` exit `1` without daemon/permission/storage/exec stderr for both container name and CID AND `podman ps -aq --filter label=hubbot.job_id=<jobId>` exit `0` with empty stdout). Exit `0`, exit `125`, any other non-zero exit, daemon error, or timeout fails closed to `quarantined` (never falsely releases the slot). On supervisor startup, `reconcileOrphanContainersOnStartup()` reaps any leftover `label=hubbot.web_worker=1` containers from a prior crash and refuses new jobs (`/health` HTTP `503` quarantined) if the daemon fails or orphans remain.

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

## Honest VM Verification Checklist (Mandatory Before Real-Engine Sign-Off)

> **Synthetic PASS != Real Execution Readiness**: All local synthetic and fake-Podman tests prove the **supervisor/proxy/adapter contract ONLY** — they do **NOT** prove real rootless Podman execution readiness or `blood-browser` engine safety. **Running this worker on A1 remains STRICTLY FORBIDDEN.**

Before any real-engine sign-off in a separate, secret-less isolated `linux/arm64` VM (NEVER A1), explicitly verify:

- [ ] **Real single-origin HTTPS/TLS (`CONNECT` + TLS verification) — EXPLICIT OPEN GATE LIMITATION**: Real single-origin HTTPS/TLS (`egress-proxy` `CONNECT` tunneling + `blood-browser v0.1.14`'s custom TLS handshake/certificate verification against an HTTPS synthetic target) has **NOT** yet been verified in the disposable HTTP synthetic smoke and remains an explicit open verification boundary before any production gate.
- [ ] **Rootless `UID 65534` write permission on `/out`**: Confirm container `--user 65534:65534` with `--userns=keep-id:uid=65534,gid=65534` writes host-readable `/out/screenshot.json` into the `0700` per-job `outDir` under rootless Podman UID mapping + SELinux `:Z` while `<perJobMetaDir>/container.cid` remains outside `/out` and unreachable to the container.
- [ ] **`network Internal=true` live verification**: Confirm `podman network inspect --format '{{.Internal}}' hubbot-web-internal` is `true`, direct internet/DNS/loopback egress from a Layer-3 container fails closed, and `egress-proxy:3128` enforces public-only pinned-IP egress.
- [ ] **Pinned image digest verification**: Verify and pin the built image digests (`@sha256:...`, zero `:latest` tags), `blood-browser v0.1.14` SHA-256 (`f3b0df5dc4b78b1e15170cfdef8dfdad90ca0632b6ed51c59e82dc6a634d992d`), and absence of Bun / `worker_supervisor.ts` / `WORKER_TOKEN` inside the Layer-3 browser image.
- [ ] **Real container termination proof & startup orphan cleanup**: Verify live `podman container exists` (`0`/`1`/`125`), `--label hubbot.web_worker=1` / `hubbot.job_id` cross-checks, cgroup `SIGKILL` against `setsid()` descendants, and crash-restart orphan reaping.

## Teardown

```bash
podman rm -f $(podman ps -aq --filter "label=hubbot.web_worker=1") egress-proxy 2>/dev/null || true
podman network rm hubbot-web-internal hubbot-web-outbound 2>/dev/null || true
```
