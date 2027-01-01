# Isolated Rootless Podman Web Browser Worker Blueprint

> **WARNING — SEPARATE ISOLATED VM LAB ONLY (DO NOT RUN ON A1)**
> - **Rootless Podman `--internal` on A1 is NOT assumed safe by itself** (A1's `firewalld` marks Podman bridge subnets `10.88.0.0/16` & `10.89.0.0/24` as `trusted`, and containers share the A1 host kernel, loopback stack, and swap pool with live Hub services and secrets).
> - Initial real-engine validation MUST run ONLY in a **separate, secret-less isolated VM / disposable test environment** against synthetic servers — NEVER on A1.
> - Synthetic/mock tests in this repository verify adapter/proxy/cancellation/policy contracts ONLY and do **NOT** certify real-environment `blood-browser` engine safety until isolated-VM real-engine tests pass.
> - In OpenHubBot, `web_observe` is **disabled by default** (`HUBBOT_WEB_BROWSER_WORKER_URL` unset), and existing A1 `broker/web_fetch.ts` stays untouched.

---

## Required Isolated-VM Resource for Real-Engine Validation

If you do not have a dedicated local ARM64 VM:
- Provision one disposable `linux/arm64` VM (e.g., separate cloud VM / microVM / QEMU arm64 guest, `>= 2 vCPU`, `2 GiB RAM`) in an isolated VPC/subnet with **zero Hub secrets, zero Vault keys, zero SSH keys, and zero network route to A1**.
- Run the standalone `broker/web_egress_proxy.ts` as a separate minimal-privilege process (with `WEB_EGRESS_PROXY_AUTH_TOKEN`, `WEB_EGRESS_PROXY_BLOCKED_IPS`, and `WEB_EGRESS_PROXY_BLOCKED_HOSTS` configured).
- Ensure the browser network namespace can reach ONLY the standalone egress proxy with **fail-closed behavior and ZERO direct fallback** (`NO_PROXY=""`).

---

## Why These Controls Are Mandatory

1. **A1 Firewalld `trusted` zone (`10.88.0.0/16`, `10.89.0.0/24`) & shared kernel**:
   - Standard Podman bridges inherit host firewalld `trusted` status on A1; even `--internal` shares the host kernel. Real-engine testing therefore belongs in a separate secret-less VM, and container networks MUST be `--internal` (zero default route).
2. **Swap pressure (4.2 / 5.0 GiB swap used on A1)**:
   - Hard cgroup v2 caps are mandatory: `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1`.
3. **Upstream `blood-browser` `v0.1.14` limits**:
   - Pre-alpha, zero external audit, unaudited custom TLS, workers are NOT a security sandbox, CodeQL does not analyze the engine, and SHA-256 pinning proves artifact integrity ONLY.
   - Unauthenticated `serve`/CDP defaults (`private_networks=true`, `files=true`, host env inheritance) are never exposed.
   - Runs as `USER 65534:65534` on a `--read-only` rootfs with `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, zero host mounts, zero Hub secrets, and `BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1`.
4. **Honest HTTPS `CONNECT` boundary**:
   - Plain HTTP may filter methods; HTTPS `CONNECT` carries encrypted TLS so the egress proxy CANNOT inspect HTTP methods inside `CONNECT`. Instead, `CONNECT` enforces port `443` only, pinned IP validation (blocking private/loopback/IMDS/non-`2000::/3` IPv6 + Hub public IP/host), proxy auth (`407`), byte/duration/connection caps, and fail-closed teardown.

---

## Isolated VM Lab Usage (Non-Production)

```bash
# Run ONLY inside a separate, secret-less isolated linux/arm64 VM (NEVER on A1):
export HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1
export WEB_EGRESS_PROXY_BLOCKED_IPS="<vm-or-hub-public-ip>"
export WEB_EGRESS_PROXY_BLOCKED_HOSTS="<vm-or-hub-public-hostname>"

chmod +x deploy/web-browser-worker/run-isolated-podman.sh
./deploy/web-browser-worker/run-isolated-podman.sh --version
```

## Teardown

```bash
podman rm -f hubbot-web-worker-lab 2>/dev/null || true
podman network rm hubbot-web-isolated 2>/dev/null || true
```
