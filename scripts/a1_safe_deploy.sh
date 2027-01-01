#!/usr/bin/env bash
# Fail-closed A1 deployment wrapper: enforces strict A1 profile, exclusive flock lock,
# canonical hubbot_db_path identity verification, mandatory admission/claim fence
# (quiesce_service + strict systemd state allowlist + fence_health_url readiness +
# SQLite BEGIN IMMEDIATE held across backup/apply/restart),
# pre-deploy systemd ExecStart verification, verified DB backup + restore-open,
# multi-file atomic staging with code-only rollback (db_auto_restore_forbidden=true).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${A1_DEPLOY_PYTHON:-python3}"

exec "${PYTHON_BIN}" "${SCRIPT_DIR}/a1_safe_deploy.py" "$@"
