#!/usr/bin/env bash
# SEPARATE ISOLATED VM LAB ONLY — DO NOT RUN ON A1 PRODUCTION!
# Rootless Podman `--internal` on A1 is NOT assumed safe by itself (firewalld
# trusted Podman subnets + shared host kernel). Run ONLY in a separate
# secret-less disposable VM against synthetic targets.
#
# Strict 3-Layer Secret-Less Isolated-VM Topology:
#   Layer 1 (`worker_supervisor.ts` controller — OUTSIDE every browser container):
#     - Runs in the dedicated isolated-VM controller UID/namespace (NOT inside
#       any browser container, NEVER attached to `hubbot-web-internal`!).
#     - Holds `WORKER_TOKEN` and spawns ephemeral per-job browser containers via
#       `PodmanPerJobContainerRunner` (`WEB_WORKER_ENGINE_DRIVER=podman-blood-browser-v0.1.14`).
#   Layer 2 (`egress-proxy` container — dual-homed bridge):
#     - Attached to BOTH `hubbot-web-internal` (verified `Internal == true`,
#       fail-closed!) AND `hubbot-web-outbound` (`env -i`, zero Hub secrets).
#   Layer 3 (Ephemeral per-job `blood-browser v0.1.14` container):
#     - Minimal secret-less single-job image (`Containerfile`: NO Bun, NO
#       `worker_supervisor.ts`, NO `WORKER_TOKEN`, NO listening port, `USER 65534:65534`).
#     - Spawned fresh per job on `hubbot-web-internal` ONLY (`--dns=none`,
#       `--add-host=egress-proxy:<internal-ip>`, separate PID/mount/net/cgroup
#       namespace per job) and destroyed via `podman kill --signal SIGKILL` +
#       `podman rm -f` + `podman inspect` absence check on completion/cancel/TTL!
set -euo pipefail

DRY_RUN=0
EXTRA_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --)
      shift
      EXTRA_ARGS+=("$@")
      break
      ;;
    *)
      EXTRA_ARGS+=("$1")
      shift
      ;;
  esac
done

if [[ "${HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY:-}" != "1" ]]; then
  echo "Refusing to run: set HUBBOT_WEB_WORKER_ISOLATED_VM_LAB_ONLY=1 ONLY inside a separate secret-less isolated VM lab (NEVER on A1)." >&2
  exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PODMAN_BIN="${PODMAN_BIN:-podman}"
BUN_BIN="${BUN_BIN:-bun}"

BROWSER_IMAGE="${HUBBOT_WEB_BROWSER_IMAGE:-localhost/openhubbot-web-browser:v0.1.14}"
PROXY_IMAGE="${HUBBOT_WEB_PROXY_IMAGE:-localhost/openhubbot-web-egress-proxy:v0.1.14}"
INTERNAL_NET="${HUBBOT_WEB_WORKER_INTERNAL_NET:-hubbot-web-internal}"
OUTBOUND_NET="${HUBBOT_WEB_WORKER_OUTBOUND_NET:-hubbot-web-outbound}"
PROXY_CONTAINER="${HUBBOT_WEB_PROXY_NAME:-egress-proxy}"
PROXY_PORT="${WEB_EGRESS_PROXY_PORT:-3128}"
WORKER_HOST="${HUBBOT_WEB_WORKER_HOST:-127.0.0.1}"
WORKER_PORT="${HUBBOT_WEB_WORKER_PORT:-18090}"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp}/hubbot-web-worker-lab"
SESSION_ROOT="${RUNTIME_DIR}/jobs"

run_cmd() {
  if [[ "${DRY_RUN}" == "1" ]]; then
    printf '[dry-run] '
    printf '%q ' "$@"
    printf '\n'
    return 0
  fi
  "$@"
}

# 1. Validate or create strictly `--internal` network (FAIL-CLOSED if existing
#    network is NOT internal!).
if "${PODMAN_BIN}" network exists "${INTERNAL_NET}" >/dev/null 2>&1; then
  is_internal="$("${PODMAN_BIN}" network inspect --format '{{.Internal}}' "${INTERNAL_NET}" 2>/dev/null | tr -d '[:space:]')"
  if [[ "${is_internal}" != "true" ]]; then
    echo "FATAL: network '${INTERNAL_NET}' already exists with Internal='${is_internal}' (expected 'true'). Refusing fail-closed!" >&2
    exit 3
  fi
else
  run_cmd "${PODMAN_BIN}" network create --internal "${INTERNAL_NET}"
fi

# 2. Ensure dedicated outbound network exists for egress-proxy ONLY.
if ! "${PODMAN_BIN}" network exists "${OUTBOUND_NET}" >/dev/null 2>&1; then
  run_cmd "${PODMAN_BIN}" network create "${OUTBOUND_NET}"
fi

# 3. Generate ephemeral per-run controller & proxy auth tokens in tmpfs (0600).
WORKER_TOKEN=""
PROXY_AUTH_TOKEN=""
TOKEN_FILE="${RUNTIME_DIR}/worker.token"
PROXY_AUTH_FILE="${RUNTIME_DIR}/proxy.token"
if [[ "${DRY_RUN}" == "1" ]]; then
  WORKER_TOKEN="<ephemeral-worker-token>"
  PROXY_AUTH_TOKEN="<ephemeral-proxy-auth-token>"
else
  mkdir -p "${RUNTIME_DIR}" "${SESSION_ROOT}"
  chmod 0700 "${RUNTIME_DIR}" "${SESSION_ROOT}"
  umask 077
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${TOKEN_FILE}"
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${PROXY_AUTH_FILE}"
  chmod 0600 "${TOKEN_FILE}" "${PROXY_AUTH_FILE}"
  WORKER_TOKEN="$(cat "${TOKEN_FILE}")"
  PROXY_AUTH_TOKEN="$(cat "${PROXY_AUTH_FILE}")"
fi

# 4. Build pinned images:
#    - Layer-2 egress-proxy image (`Containerfile.egress-proxy`)
#    - Layer-3 minimal secret-less single-job browser image (`Containerfile`:
#      NO Bun, NO worker_supervisor.ts, NO WORKER_TOKEN; verifies v0.1.14 SHA-256)
if [[ "${HUBBOT_WEB_WORKER_SKIP_BUILD:-0}" != "1" ]]; then
  run_cmd "${PODMAN_BIN}" build \
    --platform linux/arm64 \
    -f "${SCRIPT_DIR}/Containerfile.egress-proxy" \
    -t "${PROXY_IMAGE}" \
    "${REPO_ROOT}"
  run_cmd "${PODMAN_BIN}" build \
    --platform linux/arm64 \
    -f "${SCRIPT_DIR}/Containerfile" \
    -t "${BROWSER_IMAGE}" \
    "${SCRIPT_DIR}"
fi

cleanup() {
  if [[ "${DRY_RUN}" != "1" ]]; then
    # Reap any lingering ephemeral per-job browser containers and egress-proxy.
    for cid in $("${PODMAN_BIN}" ps -aq --filter "name=^hubbot-web-job-" 2>/dev/null || true); do
      "${PODMAN_BIN}" rm -f "${cid}" >/dev/null 2>&1 || true
    done
    "${PODMAN_BIN}" rm -f "${PROXY_CONTAINER}" >/dev/null 2>&1 || true
    rm -rf "${SESSION_ROOT}"
    rm -f "${TOKEN_FILE}" "${PROXY_AUTH_FILE}"
  fi
}
trap cleanup EXIT INT TERM

# 5. Layer 2: Launch standalone minimal-privilege `egress-proxy` container with
#    `env -i` (ZERO Hub DB/tokens/env inherited), attached to BOTH
#    `hubbot-web-internal` (alias `egress-proxy:3128`) AND `hubbot-web-outbound`.
run_cmd "${PODMAN_BIN}" rm -f "${PROXY_CONTAINER}" >/dev/null 2>&1 || true
run_cmd env -i \
  PATH="/usr/local/bin:/usr/bin:/bin" \
  HOME="${RUNTIME_DIR}" \
  "${PODMAN_BIN}" run -d \
    --name "${PROXY_CONTAINER}" \
    --network "${INTERNAL_NET}:alias=egress-proxy" \
    --read-only \
    --cap-drop=ALL \
    --security-opt=no-new-privileges \
    --tmpfs /tmp:rw,noexec,nosuid,size=16m \
    --memory=256m \
    --memory-swap=256m \
    --pids-limit=64 \
    --cpus=0.5 \
    --user 65534:65534 \
    --env WEB_EGRESS_PROXY_HOST=0.0.0.0 \
    --env WEB_EGRESS_PROXY_PORT="${PROXY_PORT}" \
    --env WEB_EGRESS_PROXY_AUTH_TOKEN="${PROXY_AUTH_TOKEN}" \
    --env WEB_EGRESS_PROXY_BLOCKED_IPS="${WEB_EGRESS_PROXY_BLOCKED_IPS:-}" \
    --env WEB_EGRESS_PROXY_BLOCKED_HOSTS="${WEB_EGRESS_PROXY_BLOCKED_HOSTS:-}" \
    --env WEB_EGRESS_PROXY_ALLOWED_ORIGINS="${WEB_EGRESS_PROXY_ALLOWED_ORIGINS:-}" \
    "${PROXY_IMAGE}"

run_cmd "${PODMAN_BIN}" network connect "${OUTBOUND_NET}" "${PROXY_CONTAINER}"

if [[ "${DRY_RUN}" == "1" ]]; then
  PROXY_INTERNAL_IP="10.89.0.2"
else
  PROXY_INTERNAL_IP="$("${PODMAN_BIN}" inspect --format "{{(index .NetworkSettings.Networks \"${INTERNAL_NET}\").IPAddress}}" "${PROXY_CONTAINER}" | tr -d '[:space:]')"
  if [[ -z "${PROXY_INTERNAL_IP}" ]]; then
    echo "FATAL: could not resolve ${PROXY_CONTAINER} IP on ${INTERNAL_NET}." >&2
    exit 4
  fi
fi

# 6. Layer 1: Start `worker_supervisor.ts` OUTSIDE every browser container
#    (dedicated controller UID/namespace on the isolated VM, NEVER attached to
#    `hubbot-web-internal`!). Each `/v1/observe` job spawns a fresh Layer-3
#    ephemeral Podman container (`--network hubbot-web-internal`, `--dns=none`,
#    `--add-host=egress-proxy:<PROXY_INTERNAL_IP>`, `--read-only`,
#    `--cap-drop=ALL`, `--security-opt=no-new-privileges`, `--user 65534:65534`,
#    `--memory=768m`, `--pids-limit=128`, ZERO `WORKER_TOKEN`!).
run_cmd env -i \
  PATH="/usr/local/bin:/usr/bin:/bin" \
  HOME="${HOME:-${RUNTIME_DIR}}" \
  XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-${RUNTIME_DIR}}" \
  PODMAN_BIN="${PODMAN_BIN}" \
  WEB_WORKER_ENGINE_DRIVER="podman-blood-browser-v0.1.14" \
  HUBBOT_WEB_BROWSER_IMAGE="${BROWSER_IMAGE}" \
  HUBBOT_WEB_WORKER_INTERNAL_NET="${INTERNAL_NET}" \
  HUBBOT_WEB_EGRESS_PROXY_IP="${PROXY_INTERNAL_IP}" \
  WORKER_HOST="${WORKER_HOST}" \
  WORKER_PORT="${WORKER_PORT}" \
  WORKER_TOKEN="${WORKER_TOKEN}" \
  WORKER_SESSION_ROOT="${SESSION_ROOT}" \
  HTTP_PROXY="http://worker:${PROXY_AUTH_TOKEN}@egress-proxy:${PROXY_PORT}" \
  HTTPS_PROXY="http://worker:${PROXY_AUTH_TOKEN}@egress-proxy:${PROXY_PORT}" \
  NO_PROXY="" \
  "${BUN_BIN}" run "${SCRIPT_DIR}/worker_supervisor.ts" ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}
