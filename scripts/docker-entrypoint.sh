#!/bin/sh
set -eu

is_loopback_rust_url() {
    url=${1:-}
    if [ -z "$url" ]; then
        return 0
    fi

    hostport=$url
    case $hostport in
        *://*) hostport=${hostport#*://} ;;
    esac
    hostport=${hostport%%/*}
    hostport=$(printf '%s' "$hostport" | tr '[:upper:]' '[:lower:]')

    case $hostport in
        127.0.0.1|127.0.0.1:*|localhost|localhost:*)
            return 0
            ;;
    esac
    return 1
}

# Rust-only HubBot runtime (Phase 3A-2b final cutover): the in-process TS
# engine was removed, so the Rust sidecar starts by default whenever the Rust
# sidecar URL is unset or loopback. HUBBOT_RUNTIME is a deprecated no-op.
# Explicit opt-out: HUBBOT_AUTO_START_RUST=0 (a non-loopback HUBBOT_RUST_URL
# also skips local startup because the sidecar runs elsewhere).
auto_start_rust=$(printf '%s' "${HUBBOT_AUTO_START_RUST:-1}" | tr '[:upper:]' '[:lower:]')

if [ "$auto_start_rust" != "0" ] && is_loopback_rust_url "${HUBBOT_RUST_URL:-}"; then
    if [ -z "${HUBBOT_BROKER_URL:-}" ]; then
        broker_port=${CLAUDE_PEERS_PORT:-${PORT:-7899}}
        export HUBBOT_BROKER_URL="http://127.0.0.1:${broker_port}"
    fi

    sidecar_pid=""
    app_pid=""

    stop_processes() {
        signal=$1
        trap - TERM INT
        if [ -n "$app_pid" ]; then
            kill -"$signal" "$app_pid" 2>/dev/null || true
        fi
        if [ -n "$sidecar_pid" ]; then
            kill -"$signal" "$sidecar_pid" 2>/dev/null || true
        fi
        if [ -n "$app_pid" ]; then
            wait "$app_pid" 2>/dev/null || true
        fi
        if [ -n "$sidecar_pid" ]; then
            wait "$sidecar_pid" 2>/dev/null || true
        fi
        if [ "$signal" = "INT" ]; then
            exit 130
        fi
        exit 143
    }

    on_term() {
        stop_processes TERM
    }

    on_int() {
        stop_processes INT
    }

    trap on_term TERM
    trap on_int INT

    # Vault secrets must never reach the Rust sidecar environment (same effect as
    # `unset CLAUDE_PEERS_VAULT_ADMIN_KEY CLAUDE_PEERS_VAULT_MASTER_KEY` for the
    # sidecar only; the broker app keeps them for its own vault operations).
    env -u CLAUDE_PEERS_VAULT_ADMIN_KEY -u CLAUDE_PEERS_VAULT_MASTER_KEY /app/bin/peers-hubbot &
    sidecar_pid=$!

    "$@" &
    app_pid=$!

    status=0
    wait "$app_pid" || status=$?
    trap - TERM INT
    kill -TERM "$sidecar_pid" 2>/dev/null || true
    wait "$sidecar_pid" 2>/dev/null || true
    exit "$status"
fi

exec "$@"
