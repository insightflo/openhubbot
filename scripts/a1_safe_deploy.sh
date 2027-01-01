#!/usr/bin/env bash
# Fail-closed A1 deployment wrapper: enforces strict A1 profile, exclusive flock lock,
# pre-deploy systemd ExecStart verification, verified DB backup + restore-open,
# multi-file atomic staging with code-only rollback (db_auto_restore_forbidden=true).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${A1_DEPLOY_PYTHON:-python3}"

exec "${PYTHON_BIN}" "${SCRIPT_DIR}/a1_safe_deploy.py" "$@"
