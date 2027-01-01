#!/usr/bin/env bash
# SEPARATE ISOLATED VM LAB ONLY — DO NOT RUN ON A1 PRODUCTION!
# Rootless Podman `--internal` on A1 is NOT assumed safe by itself (firewalld
# trusted Podman subnets + shared host kernel). Run ONLY in a separate
# secret-less disposable VM against synthetic targets.
set -euo pipefail

if [[ "${HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY:-}" != "1" ]]; then
  echo "Refusing to run: set HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1 ONLY inside a separate secret-less isolated VM lab (NEVER on A1)." >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

IMAGE_TAG="${HUBBOT_WEB_WORKER_IMAGE:-localhost/openhubbot-web-worker:v0.1.14}"
NETWORK_NAME="${HUBBOT_WEB_WORKER_NET:-hubbot-web-isolated}"
CONTAINER_NAME="${HUBBOT_WEB_WORKER_NAME:-hubbot-web-worker-lab}"
PROXY_PORT="${WEB_EGRESS_PROXY_PORT:-18081}"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp}/hubbot-web-worker-lab"

mkdir -p "${RUNTIME_DIR}"
chmod 0700 "${RUNTIME_DIR}"

# Generate ephemeral per-run worker & proxy auth tokens in tmpfs (never in repo/home).
TOKEN_FILE="${RUNTIME_DIR}/worker.token"
PROXY_AUTH_FILE="${RUNTIME_DIR}/proxy.token"
umask 077
head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${TOKEN_FILE}"
head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${PROXY_AUTH_FILE}"
chmod 0600 "${TOKEN_FILE}" "${PROXY_AUTH_FILE}"
PROXY_AUTH_TOKEN="$(cat "${PROXY_AUTH_FILE}")"

# 1. Create a strictly `--internal` rootless Podman network (zero default route,
#    zero direct fallback if proxy is unavailable).
if ! podman network exists "${NETWORK_NAME}"; then
  podman network create --internal "${NETWORK_NAME}"
fi

# 2. Build pinned image (verifies exact v0.1.14 SHA-256 and byte length).
if [[ "${HUBBOT_WEB_WORKER_SKIP_BUILD:-0}" != "1" ]]; then
  podman build \
    --platform linux/arm64 \
    -f "${SCRIPT_DIR}/Containerfile" \
    -t "${IMAGE_TAG}" \
    "${SCRIPT_DIR}"
fi

# 3. Launch standalone minimal-privilege egress proxy process with stripped env
#    (ZERO Hub DB/tokens/env inherited; requires Proxy-Authorization).
PROXY_HOST="${WEB_EGRESS_PROXY_HOST:-127.0.0.1}"
BUN_BIN="$(command -v bun)"
echo "[isolated-vm-lab] Starting standalone web_egress_proxy on ${PROXY_HOST}:${PROXY_PORT}" >&2
env -i \
  PATH="/usr/local/bin:/usr/bin:/bin" \
  HOME="${RUNTIME_DIR}" \
  WEB_EGRESS_PROXY_HOST="${PROXY_HOST}" \
  WEB_EGRESS_PROXY_PORT="${PROXY_PORT}" \
  WEB_EGRESS_PROXY_AUTH_TOKEN="${PROXY_AUTH_TOKEN}" \
  WEB_EGRESS_PROXY_BLOCKED_IPS="${WEB_EGRESS_PROXY_BLOCKED_IPS:-}" \
  WEB_EGRESS_PROXY_BLOCKED_HOSTS="${WEB_EGRESS_PROXY_BLOCKED_HOSTS:-}" \
  WEB_EGRESS_PROXY_ALLOWED_ORIGINS="${WEB_EGRESS_PROXY_ALLOWED_ORIGINS:-}" \
  "${BUN_BIN}" "${REPO_ROOT}/broker/web_egress_proxy.ts" &
PROXY_PID=$!

cleanup() {
  podman rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
  kill "${PROXY_PID}" >/dev/null 2>&1 || true
  rm -f "${TOKEN_FILE}" "${PROXY_AUTH_FILE}"
}
trap cleanup EXIT INT TERM

# 4. Run container with strict resource/sandbox constraints & ZERO host mounts/secrets:
#    - --read-only rootfs, --cap-drop=ALL, --security-opt=no-new-privileges
#    - --tmpfs /tmp:rw,noexec,nosuid,size=64m
#    - --memory=768m --memory-swap=768m --pids-limit=128 --cpus=1
#    - --network <internal> (fail-closed: ZERO direct fallback when proxy stops)
#    - USER 65534:65534
echo "[isolated-vm-lab] Running isolated container ${CONTAINER_NAME} on --internal network ${NETWORK_NAME}" >&2
podman run --rm \
  --name "${CONTAINER_NAME}" \
  --network "${NETWORK_NAME}" \
  --read-only \
  --cap-drop=ALL \
  --security-opt=no-new-privileges \
  --tmpfs /tmp:rw,noexec,nosuid,size=64m \
  --memory=768m \
  --memory-swap=768m \
  --pids-limit=128 \
  --cpus=1 \
  --user 65534:65534 \
  --env BLOOD_BROWSER_NO_UPDATE_NOTIFIER=1 \
  --env HTTP_PROXY="http://worker:${PROXY_AUTH_TOKEN}@${PROXY_HOST}:${PROXY_PORT}" \
  --env HTTPS_PROXY="http://worker:${PROXY_AUTH_TOKEN}@${PROXY_HOST}:${PROXY_PORT}" \
  --env NO_PROXY="" \
  "${IMAGE_TAG}" "$@"
