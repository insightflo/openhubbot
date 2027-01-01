#!/usr/bin/env bash
# SEPARATE ISOLATED VM LAB ONLY — DO NOT RUN ON A1 PRODUCTION!
# Rootless Podman `--internal` on A1 is NOT assumed safe by itself (firewalld
# trusted Podman subnets + shared host kernel). Run ONLY in a separate
# secret-less disposable VM against synthetic targets.
#
# Dual-network secret-less topology:
#   1. Internal network (`hubbot-web-internal`): MUST have `Internal == true`
#      (if already existing with `Internal != true`, fail-closed exit non-zero!).
#   2. Outbound network (`hubbot-web-outbound`): external egress ONLY for the
#      dedicated `egress-proxy` container.
#   3. `egress-proxy` container: attached to BOTH `hubbot-web-internal`
#      (serving `egress-proxy:3128` with per-run random auth token) AND
#      `hubbot-web-outbound`, with stripped `env -i` (zero Hub secrets).
#   4. Browser worker container: attached ONLY to `hubbot-web-internal` with
#      `--dns=none` + `--add-host=egress-proxy:<internal-ip>` so its namespace
#      can connect ONLY to `egress-proxy:3128` (ZERO `127.0.0.1` proxy URL,
#      ZERO direct outbound route, ZERO external DNS).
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

WORKER_IMAGE="${HUBBOT_WEB_WORKER_IMAGE:-localhost/openhubbot-web-worker:v0.1.14}"
PROXY_IMAGE="${HUBBOT_WEB_PROXY_IMAGE:-localhost/openhubbot-web-egress-proxy:v0.1.14}"
INTERNAL_NET="${HUBBOT_WEB_WORKER_INTERNAL_NET:-hubbot-web-internal}"
OUTBOUND_NET="${HUBBOT_WEB_WORKER_OUTBOUND_NET:-hubbot-web-outbound}"
PROXY_CONTAINER="${HUBBOT_WEB_PROXY_NAME:-egress-proxy}"
WORKER_CONTAINER="${HUBBOT_WEB_WORKER_NAME:-hubbot-web-worker-lab}"
PROXY_PORT="${WEB_EGRESS_PROXY_PORT:-3128}"
WORKER_PORT="${HUBBOT_WEB_WORKER_PORT:-18090}"
RUNTIME_DIR="${XDG_RUNTIME_DIR:-/tmp}/hubbot-web-worker-lab"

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

# 3. Generate ephemeral per-run worker & proxy auth tokens in tmpfs (0600).
WORKER_TOKEN=""
PROXY_AUTH_TOKEN=""
TOKEN_FILE="${RUNTIME_DIR}/worker.token"
PROXY_AUTH_FILE="${RUNTIME_DIR}/proxy.token"
if [[ "${DRY_RUN}" == "1" ]]; then
  WORKER_TOKEN="<ephemeral-worker-token>"
  PROXY_AUTH_TOKEN="<ephemeral-proxy-auth-token>"
else
  mkdir -p "${RUNTIME_DIR}"
  chmod 0700 "${RUNTIME_DIR}"
  umask 077
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${TOKEN_FILE}"
  head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "${PROXY_AUTH_FILE}"
  chmod 0600 "${TOKEN_FILE}" "${PROXY_AUTH_FILE}"
  WORKER_TOKEN="$(cat "${TOKEN_FILE}")"
  PROXY_AUTH_TOKEN="$(cat "${PROXY_AUTH_FILE}")"
fi

# 4. Build pinned images (worker verifies v0.1.14 SHA-256 & byte length).
if [[ "${HUBBOT_WEB_WORKER_SKIP_BUILD:-0}" != "1" ]]; then
  run_cmd "${PODMAN_BIN}" build \
    --platform linux/arm64 \
    -f "${SCRIPT_DIR}/Containerfile.egress-proxy" \
    -t "${PROXY_IMAGE}" \
    "${REPO_ROOT}"
  run_cmd "${PODMAN_BIN}" build \
    --platform linux/arm64 \
    -f "${SCRIPT_DIR}/Containerfile" \
    -t "${WORKER_IMAGE}" \
    "${SCRIPT_DIR}"
fi

cleanup() {
  if [[ "${DRY_RUN}" != "1" ]]; then
    "${PODMAN_BIN}" rm -f "${WORKER_CONTAINER}" >/dev/null 2>&1 || true
    "${PODMAN_BIN}" rm -f "${PROXY_CONTAINER}" >/dev/null 2>&1 || true
    rm -f "${TOKEN_FILE}" "${PROXY_AUTH_FILE}"
  fi
}
trap cleanup EXIT INT TERM

# 5. Launch standalone minimal-privilege `egress-proxy` container with `env -i`
#    (ZERO Hub DB/tokens/env inherited), attached to BOTH `hubbot-web-internal`
#    (alias `egress-proxy:3128`) AND `hubbot-web-outbound`.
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
  PROXY_INTERNAL_IP="<egress-proxy-internal-ip>"
else
  PROXY_INTERNAL_IP="$("${PODMAN_BIN}" inspect --format "{{(index .NetworkSettings.Networks \"${INTERNAL_NET}\").IPAddress}}" "${PROXY_CONTAINER}" | tr -d '[:space:]')"
  if [[ -z "${PROXY_INTERNAL_IP}" ]]; then
    echo "FATAL: could not resolve ${PROXY_CONTAINER} IP on ${INTERNAL_NET}." >&2
    exit 4
  fi
fi

# 6. Run browser worker supervisor container attached ONLY to `hubbot-web-internal`:
#    - ZERO outbound network, ZERO host network, ZERO `127.0.0.1` proxy URL
#    - `--dns=none` + `--add-host=egress-proxy:<PROXY_INTERNAL_IP>` so browser
#      namespace can resolve & connect ONLY to `egress-proxy:3128`!
#    - `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`
#    - `--tmpfs /tmp:rw,noexec,nosuid,size=64m`
#    - `--memory=768m --memory-swap=768m --pids-limit=128 --cpus=1`
#    - `--user 65534:65534`
run_cmd env -i \
  PATH="/usr/local/bin:/usr/bin:/bin" \
  HOME="${RUNTIME_DIR}" \
  "${PODMAN_BIN}" run --rm \
    --name "${WORKER_CONTAINER}" \
    --network "${INTERNAL_NET}:alias=web-worker" \
    --dns=none \
    --add-host="egress-proxy:${PROXY_INTERNAL_IP}" \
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
    --env WORKER_HOST=0.0.0.0 \
    --env WORKER_PORT="${WORKER_PORT}" \
    --env WORKER_TOKEN="${WORKER_TOKEN}" \
    --env HTTP_PROXY="http://worker:${PROXY_AUTH_TOKEN}@egress-proxy:${PROXY_PORT}" \
    --env HTTPS_PROXY="http://worker:${PROXY_AUTH_TOKEN}@egress-proxy:${PROXY_PORT}" \
    --env NO_PROXY="" \
    "${WORKER_IMAGE}" ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}
