#!/usr/bin/env python3
"""Fail-closed A1 deployment preflight, verified backup, atomic apply, and post-verify guard.

Strict Python 3.9 compatible (Oracle Linux 9 / A1 target):
- Zero external dependencies (stdlib only).
- No `from __future__ import annotations`, no PEP 604 `X | Y` unions,
  no `match`/`case`, and no backslashes inside f-string expressions.

Safety invariants:
- Concurrency lock (`fcntl.flock`, non-blocking exclusive) acquired at startup.
- Strict A1 required-profile enforcement (default ON: non-empty databases including
  required core A1 DBs `peers.db` + `hubbot-rust.db`, non-empty `required_tables`
  per DB verified on BOTH live DB and restore-opened backup snapshot, non-empty
  `health_url`, explicit `min_free_bytes > 0`, non-empty `backup_extra_files`,
  exact canonical `(realpath, st_dev, st_ino)` identity enforcement for
  `hubbot_db_path` and live service `HUBBOT_DB_PATH`, mandatory `admission_fence`
  strictly in mode `quiesce_service` with `fence_health_url` required whenever
  `target_service != fence_service`).
- Strict systemd state allowlist (fail-closed):
  - `target_service` MUST be strictly `active` initially (Stage 2, exit 20).
  - `fence_service` MUST be strictly `active` pre-stop (exit 21; never stops a non-active unit).
  - `fence_service` MUST be strictly `inactive` post-stop and at every intermediate
    checkpoint (`before_apply`, `before_file_swap`, `before_restart`).
  - Post-recovery `fence_service` MUST report `is-active == "active"` AND pass
    `fence_health_url` HTTP 200 readiness (otherwise never returns rc=0; exit 55).
- Continuous admission/claim fence held from post-Stage-2 through Stage 5:
  service-side quiesce (`systemctl stop <fence_service>`) PLUS live SQLite
  `BEGIN IMMEDIATE` writer-blocking transaction on canonical `hubbot-rust.db`
  with `PRAGMA data_version` and active-job invariants asserted before Stage 4
  file swap and before Stage 5 restart.
- Pre-deploy live systemd `ExecStart` (and active `/proc/<MainPID>/cmdline` + `cwd`)
  verified against `expected_executed_path` BEFORE any file write or restart.
- Multi-file atomic staging (stage + fsync ALL target temp files before ANY replace)
  with pre-deploy copies under `<backup_dir>/code-pre-deploy/` and immediate code-only
  rollback on mid-swap or pre-restart fence failure.
- Production SQLite databases are NEVER auto-restored from past snapshots
  (`db_auto_restore_forbidden: true`).

Stage ordering (strictly fail-closed; ANY pre-apply failure aborts with
files_replaced=0 and restarts_invoked=0):
  Stage 0: acquire_lock       (exit 11)
  Stage 1: validate_manifest  (exit 10)
  Stage 2: preflight_checks   (exit 20; admission_fence sub-stage exit 21)
  Stage 3: backup_and_verify  (exit 30; restore_open sub-stage exit 31)
  --- HARD GATE (Stages 0, 1, 2, fence, AND 3 must all succeed 100%) ---
  Stage 4: apply_files        (exit 40; code-only rollback on mid-swap failure, 0 restarts, 0 DB touches)
  Stage 5: restart_service    (exit 50)
  Stage 6: post_verify        (exit 60)
"""

import argparse
import datetime
import fcntl
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

EXIT_OK = 0
EXIT_USAGE_ERROR = 2
EXIT_VALIDATE_MANIFEST = 10
EXIT_LOCK_CONTENTION = 11
EXIT_PREFLIGHT_CHECKS = 20
EXIT_ADMISSION_FENCE = 21
EXIT_BACKUP_AND_VERIFY = 30
EXIT_RESTORE_OPEN = 31
EXIT_APPLY_FILES = 40
EXIT_RESTART_SERVICE = 50
EXIT_FENCE_RECOVERY_FAILED = 55
EXIT_POST_VERIFY = 60
EXIT_SIGINT = 130
EXIT_SIGTERM = 143

STAGE_ACQUIRE_LOCK = "acquire_lock"
STAGE_VALIDATE_MANIFEST = "validate_manifest"
STAGE_PREFLIGHT_CHECKS = "preflight_checks"
STAGE_ADMISSION_FENCE = "admission_fence"
STAGE_BACKUP_AND_VERIFY = "backup_and_verify"
STAGE_RESTORE_OPEN = "restore_open"
STAGE_APPLY_FILES = "apply_files"
STAGE_RESTART_SERVICE = "restart_service"
STAGE_FENCE_RECOVERY = "fence_recovery"
STAGE_POST_VERIFY = "post_verify"

DEFAULT_PROFILE = "a1"
ALLOWED_PROFILES = ("a1",)
ALLOWED_FENCE_MODES = ("quiesce_service",)
DEFAULT_FENCE_SERVICE_TIMEOUT = 30.0
DEFAULT_REQUIRED_DB_NAMES = ("peers.db", "hubbot-rust.db")
DEFAULT_LOCK_FILENAME = ".a1-safe-deploy.lock"
DB_AUTO_RESTORE_FORBIDDEN = True

IN_FLIGHT_JOB_STATUSES = ("running", "queued", "in_progress", "claimed")
FAULT_INJECT_ENV = "A1_DEPLOY_FAULT_INJECT"

SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
OCTAL_MODE_RE = re.compile(r"^0?[0-7]{3,4}$")
PYTHON_BIN_RE = re.compile(r"^python3(\.[0-9]+)?$")
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")

SCRIPT_RUNTIMES = frozenset(
    (
        "bun",
        "node",
        "nodejs",
        "deno",
        "python",
        "python3",
        "bash",
        "sh",
        "zsh",
        "ruby",
        "perl",
    )
)

INLINE_CODE_FLAGS = frozenset(("-c", "-e", "--eval", "--print", "-p"))

RUNTIME_VALUE_FLAGS = frozenset(
    (
        "--cwd",
        "-C",
        "--env-file",
        "--config",
        "-r",
        "--require",
        "--preload",
        "--import",
        "--conditions",
        "--loader",
        "--tsconfig-override",
        "--define",
        "-d",
    )
)


class DeployStageError(Exception):
    """Structured fail-closed stage error carrying exact stage and exit code."""

    def __init__(
        self,
        stage: str,
        exit_code: int,
        message: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super(DeployStageError, self).__init__(message)
        self.stage = stage
        self.exit_code = exit_code
        self.message = message
        self.details = details if details is not None else {}


class DeployInterruptedError(BaseException):
    """Deterministic signal interruption error so try/finally cleanup always executes."""

    def __init__(self, signal_name: str, signum: int, exit_code: int) -> None:
        super(DeployInterruptedError, self).__init__(
            "Deployment interrupted by signal " + signal_name + " (" + str(signum) + ")"
        )
        self.signal_name = signal_name
        self.signum = signum
        self.exit_code = exit_code
        self.rollback_details: Optional[Dict[str, Any]] = None


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_stamp() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _sha256_file(path: Path) -> Tuple[str, int]:
    digest = hashlib.sha256()
    total_bytes = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
            total_bytes += len(chunk)
    return digest.hexdigest(), total_bytes


def _canonical_path(path_str: str) -> str:
    """Resolve symlinks on parent directory even if leaf file does not exist yet."""
    expanded = os.path.abspath(os.path.expanduser(path_str))
    parent = os.path.dirname(expanded)
    base = os.path.basename(expanded)
    if os.path.exists(parent):
        return os.path.join(os.path.realpath(parent), base)
    return os.path.normpath(expanded)


def _file_canonical_identity(path_str: str) -> Tuple[str, int, int]:
    """Return exact canonical file identity (realpath, st_dev, st_ino)."""
    real_path = os.path.realpath(path_str)
    st = os.stat(real_path)
    return (real_path, int(st.st_dev), int(st.st_ino))


def _identity_to_dict(identity: Tuple[str, int, int]) -> Dict[str, Any]:
    return {
        "realpath": identity[0],
        "st_dev": int(identity[1]),
        "st_ino": int(identity[2]),
    }


def _identity_from_dict(data: Dict[str, Any]) -> Tuple[str, int, int]:
    return (str(data["realpath"]), int(data["st_dev"]), int(data["st_ino"]))


def _validate_http_url(raw_url: Any, context: str) -> str:
    url = _validate_non_empty_str(raw_url, context)
    if not (url.startswith("http://") or url.startswith("https://")):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            context + " must start with http:// or https://",
            {"field": context, "url": url},
        )
    parsed = urllib.parse.urlparse(url)
    if not parsed.netloc:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            context + " must include a valid host",
            {"field": context, "url": url},
        )
    return url


def _validate_positive_timeout(raw_val: Any, context: str, default_val: float) -> float:
    if raw_val is None:
        return default_val
    if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or float(raw_val) <= 0.0:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            context + " must be a positive number (> 0)",
            {"field": context, "value": raw_val},
        )
    return float(raw_val)


def _parse_systemd_inline_environment(raw: str) -> Dict[str, str]:
    """Parse `systemctl show -p Environment --value` into {KEY: VALUE}.

    Systemd emits space-separated `KEY=VALUE` tokens, double-quoting tokens
    that contain whitespace or special characters.
    """
    result: Dict[str, str] = {}
    text = raw.strip()
    if not text:
        return result
    try:
        tokens = shlex.split(text, posix=True)
    except ValueError as exc:
        raise ValueError("Failed to parse systemd Environment property: " + str(exc))
    for token in tokens:
        if "=" not in token:
            continue
        key, val = token.split("=", 1)
        key = key.strip()
        if not key:
            continue
        result[key] = val
    return result


def _parse_systemd_environment_files(raw: str) -> List[Tuple[str, bool]]:
    """Parse `systemctl show -p EnvironmentFiles --value` into [(path, ignore_errors), ...]."""
    entries: List[Tuple[str, bool]] = []
    text = raw.strip()
    if not text:
        return entries
    for match in re.finditer(r"(\S+)(?:\s+\(ignore_errors=(yes|no)\))?", text):
        token = match.group(1).strip()
        ignore_flag = match.group(2)
        if not token:
            continue
        ignore_errors = False
        if token.startswith("-"):
            ignore_errors = True
            token = token[1:]
        if ignore_flag == "yes":
            ignore_errors = True
        if token:
            entries.append((token, ignore_errors))
    return entries


def _extract_env_var_from_file(env_file: Path, var_name: str) -> Optional[str]:
    """Read a systemd EnvironmentFile and return the last value for var_name, if defined."""
    found: Optional[str] = None
    content = env_file.read_text(encoding="utf-8")
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        if key.strip() != var_name:
            continue
        val = val.strip()
        if len(val) >= 2 and (
            (val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")
        ):
            val = val[1:-1]
        found = val
    return found


def _resolve_systemd_unit_env_var(
    systemctl_bin: str,
    service: str,
    var_name: str,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """Resolve an env var from systemd unit `Environment` + `EnvironmentFiles` (plural).

    Follows real systemd property names and precedence:
    1. Inline `Environment` (`systemctl show -p Environment --value <service>`)
    2. `EnvironmentFiles` (`systemctl show -p EnvironmentFiles --value <service>`) in order
       (later entries override earlier entries and inline `Environment`).

    Fails closed (EXIT_PREFLIGHT_CHECKS) if systemctl fails, `Environment` cannot be
    parsed, or any non-`ignore_errors` file in `EnvironmentFiles` is missing/unreadable.
    """
    try:
        inline_proc = _run_systemctl(
            systemctl_bin,
            ["show", "-p", "Environment", "--value", service],
            timeout=30.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query systemd Environment for service " + service + ": " + str(exc),
            {"service": service, "var_name": var_name},
        )
    if inline_proc.returncode != 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "systemctl show -p Environment --value failed for service "
            + service
            + " (rc="
            + str(inline_proc.returncode)
            + ")",
            {
                "service": service,
                "var_name": var_name,
                "returncode": inline_proc.returncode,
                "stderr": inline_proc.stderr.strip(),
            },
        )
    try:
        inline_env = _parse_systemd_inline_environment(inline_proc.stdout)
    except ValueError as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to parse systemd Environment for service " + service + ": " + str(exc),
            {"service": service, "var_name": var_name},
        )

    try:
        files_proc = _run_systemctl(
            systemctl_bin,
            ["show", "-p", "EnvironmentFiles", "--value", service],
            timeout=30.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query systemd EnvironmentFiles for service " + service + ": " + str(exc),
            {"service": service, "var_name": var_name},
        )
    if files_proc.returncode != 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "systemctl show -p EnvironmentFiles --value failed for service "
            + service
            + " (rc="
            + str(files_proc.returncode)
            + ")",
            {
                "service": service,
                "var_name": var_name,
                "returncode": files_proc.returncode,
                "stderr": files_proc.stderr.strip(),
            },
        )

    env_files = _parse_systemd_environment_files(files_proc.stdout)
    resolved_val: Optional[str] = None
    resolved_source: Optional[str] = None
    inline_val: Optional[str] = None
    env_file_val: Optional[str] = None

    if var_name in inline_env:
        candidate_inline = inline_env[var_name].strip()
        if candidate_inline:
            inline_val = candidate_inline
            resolved_val = candidate_inline
            resolved_source = "Environment"

    checked_env_files: List[str] = []
    for env_file_str, ignore_errors in env_files:
        env_file_path = Path(env_file_str)
        if not env_file_path.is_file():
            if ignore_errors:
                continue
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Required EnvironmentFile for service " + service + " does not exist: " + env_file_str,
                {"service": service, "environment_file": env_file_str, "var_name": var_name},
            )
        try:
            found_val = _extract_env_var_from_file(env_file_path, var_name)
        except (OSError, UnicodeDecodeError) as exc:
            if ignore_errors:
                continue
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Failed to read EnvironmentFile " + env_file_str + ": " + str(exc),
                {"service": service, "environment_file": env_file_str, "var_name": var_name},
            )
        checked_env_files.append(env_file_str)
        if found_val is not None and found_val.strip():
            env_file_val = found_val.strip()
            resolved_val = env_file_val
            resolved_source = "EnvironmentFiles:" + env_file_str

    meta: Dict[str, Any] = {
        "service": service,
        "var_name": var_name,
        "environment_checked": True,
        "environment_files_checked": True,
        "environment_files": checked_env_files,
        "inline_value": inline_val,
        "environment_file_value": env_file_val,
        "resolved_value": resolved_val,
        "resolved_source": resolved_source,
    }
    return resolved_val, meta


def _query_active_hubbot_jobs_on_conn(
    conn: sqlite3.Connection,
    db_label: str,
    stage: str,
    exit_code: int,
    require_table: bool = True,
) -> Optional[List[Dict[str, Any]]]:
    """Query active hubbot_jobs rows on an open connection.

    Returns None if require_table=False and hubbot_jobs table does not exist.
    """
    table_row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'hubbot_jobs'"
    ).fetchone()
    if table_row is None:
        if require_table:
            raise DeployStageError(
                stage,
                exit_code,
                "hubbot_jobs table missing in " + db_label,
                {"db_path": db_label},
            )
        return None

    cols = [
        str(r[1])
        for r in conn.execute("PRAGMA table_info(hubbot_jobs)").fetchall()
    ]
    if "status" not in cols:
        raise DeployStageError(
            stage,
            exit_code,
            "hubbot_jobs table missing 'status' column in " + db_label,
            {"db_path": db_label, "columns": cols},
        )

    if "id" in cols:
        id_col = "id"
    elif "job_id" in cols:
        id_col = "job_id"
    else:
        id_col = "rowid"

    status_placeholders = ", ".join(["?" for _ in IN_FLIGHT_JOB_STATUSES])
    query = (
        "SELECT "
        + id_col
        + " AS job_id, status FROM hubbot_jobs "
        + "WHERE LOWER(COALESCE(status, '')) IN ("
        + status_placeholders
        + ") ORDER BY "
        + id_col
    )
    rows = conn.execute(query, tuple(IN_FLIGHT_JOB_STATUSES)).fetchall()
    return [
        {"db": db_label, "job_id": row[0], "status": str(row[1])}
        for row in rows
    ]


def _check_all_dbs_for_active_hubbot_jobs(
    plan: Dict[str, Any],
    stage: str,
    exit_code: int,
    skip_canonical_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Defense-in-depth scan of EVERY DB in plan['databases'] containing a hubbot_jobs table."""
    canonical_hubbot_path = str(plan["hubbot_db_path"])
    all_active: List[Dict[str, Any]] = []
    for db_spec in plan["databases"]:
        db_path_str = str(db_spec["path"])
        if skip_canonical_path is not None and db_path_str == skip_canonical_path:
            continue
        is_canonical = (db_path_str == canonical_hubbot_path)
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _open_sqlite_readonly(Path(db_path_str))
            active_rows = _query_active_hubbot_jobs_on_conn(
                conn=conn,
                db_label=db_path_str,
                stage=stage,
                exit_code=exit_code,
                require_table=is_canonical,
            )
            if active_rows:
                all_active.extend(active_rows)
        except DeployStageError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise DeployStageError(
                stage,
                exit_code,
                "Failed to inspect hubbot_jobs in " + db_path_str + ": " + str(exc),
                {"db_name": db_spec["name"], "db_path": db_path_str},
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return all_active


def _snapshot_hubbot_continuity(
    hubbot_db_path: str,
    stage: str = STAGE_PREFLIGHT_CHECKS,
    exit_code: int = EXIT_PREFLIGHT_CHECKS,
    conn: Optional[sqlite3.Connection] = None,
) -> Dict[str, Any]:
    """Read-only continuity snapshot of waiting hubbot_jobs and hubbot_pending_report_inbox."""
    owns_conn = conn is None
    active_conn: Optional[sqlite3.Connection] = conn
    try:
        if active_conn is None:
            active_conn = _open_sqlite_readonly(Path(hubbot_db_path))

        table_row = active_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'hubbot_jobs'"
        ).fetchone()
        if table_row is None:
            raise DeployStageError(
                stage,
                exit_code,
                "hubbot_jobs table missing in " + hubbot_db_path,
                {"db_path": hubbot_db_path},
            )

        cols = [
            str(r[1])
            for r in active_conn.execute("PRAGMA table_info(hubbot_jobs)").fetchall()
        ]
        if "status" not in cols:
            raise DeployStageError(
                stage,
                exit_code,
                "hubbot_jobs table missing 'status' column in " + hubbot_db_path,
                {"db_path": hubbot_db_path, "columns": cols},
            )
        if "id" in cols:
            id_col = "id"
        elif "job_id" in cols:
            id_col = "job_id"
        else:
            id_col = "rowid"
        has_kind = "kind" in cols

        if has_kind:
            query = (
                "SELECT "
                + id_col
                + " AS id, status, kind FROM hubbot_jobs "
                + "WHERE LOWER(COALESCE(status, '')) = 'waiting' "
                + "ORDER BY "
                + id_col
            )
        else:
            query = (
                "SELECT "
                + id_col
                + " AS id, status FROM hubbot_jobs "
                + "WHERE LOWER(COALESCE(status, '')) = 'waiting' "
                + "ORDER BY "
                + id_col
            )
        waiting_rows = active_conn.execute(query).fetchall()
        waiting_jobs: List[Dict[str, Any]] = []
        for row in waiting_rows:
            entry: Dict[str, Any] = {
                "id": row[0],
                "status": str(row[1]),
            }
            if has_kind:
                entry["kind"] = row[2]
            waiting_jobs.append(entry)

        inbox_table_row = active_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'hubbot_pending_report_inbox'"
        ).fetchone()
        if inbox_table_row is None:
            pending_report_inbox: Dict[str, Any] = {"table_present": False}
        else:
            inbox_cols = [
                str(r[1])
                for r in active_conn.execute(
                    "PRAGMA table_info(hubbot_pending_report_inbox)"
                ).fetchall()
            ]
            inbox_id_col = "id" if "id" in inbox_cols else "rowid"
            inbox_rows = active_conn.execute(
                "SELECT " + inbox_id_col + " FROM hubbot_pending_report_inbox ORDER BY " + inbox_id_col
            ).fetchall()
            inbox_ids = [r[0] for r in inbox_rows]
            pending_report_inbox = {
                "table_present": True,
                "count": len(inbox_ids),
                "ids": inbox_ids,
            }

        return {
            "hubbot_db_path": hubbot_db_path,
            "waiting_jobs_count": len(waiting_jobs),
            "waiting_jobs": waiting_jobs,
            "pending_report_inbox": pending_report_inbox,
        }
    except DeployStageError:
        raise
    except (sqlite3.Error, OSError) as exc:
        raise DeployStageError(
            stage,
            exit_code,
            "Failed to snapshot hubbot continuity in " + hubbot_db_path + ": " + str(exc),
            {"hubbot_db_path": hubbot_db_path},
        )
    finally:
        if owns_conn and active_conn is not None:
            try:
                active_conn.close()
            except sqlite3.Error:
                pass


def _waiting_jobs_preserved(
    pre_snapshot: Dict[str, Any],
    post_snapshot: Dict[str, Any],
) -> bool:
    """Compare pre vs post waiting_jobs by (id, status) order."""
    pre_pairs = [
        (item["id"], item["status"])
        for item in pre_snapshot.get("waiting_jobs", [])
    ]
    post_pairs = [
        (item["id"], item["status"])
        for item in post_snapshot.get("waiting_jobs", [])
    ]
    return pre_pairs == post_pairs


def _fsync_directory(dir_path: Path) -> None:
    """Best-effort directory fsync after atomic os.replace."""
    dir_fd = -1
    try:
        dir_fd = os.open(str(dir_path), os.O_RDONLY)
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        if dir_fd >= 0:
            try:
                os.close(dir_fd)
            except OSError:
                pass


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.resolve()
    uri = "file:" + urllib.parse.quote(str(resolved)) + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_octal_mode(raw_mode: Any, context: str) -> int:
    if not isinstance(raw_mode, str) or not OCTAL_MODE_RE.match(raw_mode.strip()):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Invalid file mode for " + context + ": expected octal string like '0644'",
            {"mode": raw_mode},
        )
    parsed = int(raw_mode.strip(), 8)
    if parsed < 0 or parsed > 0o777:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "File mode out of range 0000..0777 for " + context,
            {"mode": raw_mode},
        )
    return parsed


def _validate_sha256_field(value: Any, context: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.match(value.strip()):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Invalid SHA-256 for " + context + ": must be 64 hex chars",
            {"field": context},
        )
    return value.strip().lower()


def _validate_non_empty_str(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Missing or empty string field: " + context,
            {"field": context},
        )
    return value.strip()


def _validate_safe_basename(value: Any, context: str) -> str:
    name = _validate_non_empty_str(value, context)
    if "/" in name or "\\" in name or name in (".", "..") or os.path.basename(name) != name:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            context + " must be a safe basename without path separators",
            {"name": name},
        )
    return name


def _acquire_deploy_lock(lock_path: Path) -> Any:
    """Acquire an exclusive non-blocking fcntl.flock lock; fail closed immediately on contention."""
    try:
        lock_parent = lock_path.parent
        if str(lock_parent):
            os.makedirs(str(lock_parent), exist_ok=True)
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        fh = os.fdopen(fd, "r+", encoding="utf-8")
    except OSError as exc:
        raise DeployStageError(
            STAGE_ACQUIRE_LOCK,
            EXIT_LOCK_CONTENTION,
            "Failed to open deploy lock file " + str(lock_path) + ": " + str(exc),
            {"lock_file": str(lock_path)},
        )

    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError) as exc:
        try:
            fh.close()
        except OSError:
            pass
        raise DeployStageError(
            STAGE_ACQUIRE_LOCK,
            EXIT_LOCK_CONTENTION,
            "Concurrent deployment detected; lock file is held: " + str(lock_path),
            {"lock_file": str(lock_path), "error": str(exc)},
        )

    try:
        fh.seek(0)
        fh.truncate()
        fh.write(
            json.dumps(
                {"pid": os.getpid(), "acquired_at_utc": _utc_now_iso()},
                sort_keys=True,
            )
            + "\n"
        )
        fh.flush()
        os.fsync(fh.fileno())
    except OSError:
        pass
    return fh


def _release_deploy_lock(lock_fh: Any) -> None:
    if lock_fh is None:
        return
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        lock_fh.close()
    except OSError:
        pass


def stage_validate_manifest(
    manifest_path: Path,
    service_override: Optional[str],
    health_url_override: Optional[str],
    hubbot_db_override: Optional[str],
    backup_root: str,
    profile: str = DEFAULT_PROFILE,
) -> Dict[str, Any]:
    """Stage 1: Strictly validate manifest JSON, A1 required profile, source SHAs, dest parents, and exec_check."""
    if profile not in ALLOWED_PROFILES:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Unsupported deploy profile: " + str(profile),
            {"profile": profile, "allowed_profiles": list(ALLOWED_PROFILES)},
        )

    if not backup_root or not backup_root.strip():
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "backup_root must be a non-empty directory path",
        )

    if not manifest_path.is_file():
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest file does not exist or is not a regular file: " + str(manifest_path),
            {"manifest_path": str(manifest_path)},
        )

    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
        raw_manifest = json.loads(raw_text)
    except (OSError, ValueError) as exc:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Failed to read/parse manifest JSON: " + str(exc),
            {"manifest_path": str(manifest_path)},
        )

    if not isinstance(raw_manifest, dict):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest root must be a JSON object",
        )

    # 1. Validate required_db_names (safe non-empty default: ["peers.db", "hubbot-rust.db"])
    required_db_names: List[str] = []
    if "required_db_names" in raw_manifest:
        raw_req_dbs = raw_manifest.get("required_db_names")
        if not isinstance(raw_req_dbs, list) or len(raw_req_dbs) == 0:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Manifest 'required_db_names' must be a non-empty list of database names",
                {"required_db_names": raw_req_dbs},
            )
        seen_req_names: Set[str] = set()
        for idx, req_name_raw in enumerate(raw_req_dbs):
            req_name = _validate_safe_basename(
                req_name_raw, "required_db_names[" + str(idx) + "]"
            )
            if req_name in seen_req_names:
                raise DeployStageError(
                    STAGE_VALIDATE_MANIFEST,
                    EXIT_VALIDATE_MANIFEST,
                    "Duplicate entry in required_db_names: " + req_name,
                    {"name": req_name},
                )
            seen_req_names.add(req_name)
            required_db_names.append(req_name)
    else:
        required_db_names = list(DEFAULT_REQUIRED_DB_NAMES)

    # 2. Validate databases (strictly non-empty; must include all required_db_names; non-empty required_tables per DB)
    raw_dbs = raw_manifest.get("databases")
    if not isinstance(raw_dbs, list) or len(raw_dbs) == 0:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'databases' must be a non-empty list (empty databases is forbidden)",
            {"required_db_names": required_db_names},
        )

    validated_dbs: List[Dict[str, Any]] = []
    seen_db_names: Set[str] = set()
    db_by_name: Dict[str, Dict[str, Any]] = {}
    db_resolved_paths: Set[str] = set()
    for idx, entry in enumerate(raw_dbs):
        ctx = "databases[" + str(idx) + "]"
        if not isinstance(entry, dict):
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                ctx + " must be an object",
            )
        db_name = _validate_safe_basename(entry.get("name"), ctx + ".name")
        if db_name in seen_db_names:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Duplicate database name in manifest: " + db_name,
                {"name": db_name},
            )
        seen_db_names.add(db_name)

        db_path_str = _validate_non_empty_str(entry.get("path"), ctx + ".path")
        db_path = Path(db_path_str)
        if not db_path.is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Database file does not exist: " + db_path_str,
                {"name": db_name, "path": db_path_str},
            )

        raw_req_tables = entry.get("required_tables")
        if not isinstance(raw_req_tables, list) or len(raw_req_tables) == 0:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                ctx + ".required_tables must be a non-empty list of table names",
                {"name": db_name},
            )

        required_tables: List[str] = []
        seen_tables: Set[str] = set()
        for t_idx, table_name in enumerate(raw_req_tables):
            t_ctx = ctx + ".required_tables[" + str(t_idx) + "]"
            t_name = _validate_non_empty_str(table_name, t_ctx)
            if not SQL_IDENT_RE.match(t_name):
                raise DeployStageError(
                    STAGE_VALIDATE_MANIFEST,
                    EXIT_VALIDATE_MANIFEST,
                    "Invalid SQLite table identifier in " + t_ctx + ": " + t_name,
                    {"table": t_name},
                )
            if t_name in seen_tables:
                raise DeployStageError(
                    STAGE_VALIDATE_MANIFEST,
                    EXIT_VALIDATE_MANIFEST,
                    "Duplicate table name in " + ctx + ".required_tables: " + t_name,
                    {"name": db_name, "table": t_name},
                )
            seen_tables.add(t_name)
            required_tables.append(t_name)

        try:
            db_identity = _file_canonical_identity(str(db_path))
        except OSError as exc:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Failed to resolve canonical identity for database " + db_name + ": " + str(exc),
                {"name": db_name, "path": db_path_str},
            )
        resolved_db_path = db_identity[0]
        db_spec = {
            "name": db_name,
            "path": resolved_db_path,
            "identity": _identity_to_dict(db_identity),
            "required_tables": required_tables,
        }
        validated_dbs.append(db_spec)
        db_by_name[db_name] = db_spec
        db_resolved_paths.add(resolved_db_path)

    missing_required_dbs = [name for name in required_db_names if name not in seen_db_names]
    if missing_required_dbs:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest missing required A1 database(s): " + ", ".join(missing_required_dbs),
            {
                "profile": profile,
                "required_db_names": required_db_names,
                "missing_required_dbs": missing_required_dbs,
                "present_db_names": sorted(seen_db_names),
            },
        )

    # 3. Canonical identity enforcement for hubbot-rust.db & hubbot_db_path
    canonical_hubbot_spec: Optional[Dict[str, Any]] = db_by_name.get("hubbot-rust.db")
    if canonical_hubbot_spec is None:
        hubbot_candidates = [
            d for d in validated_dbs if "hubbot_jobs" in d["required_tables"]
        ]
        if len(hubbot_candidates) == 1:
            canonical_hubbot_spec = hubbot_candidates[0]
        elif len(hubbot_candidates) > 1:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Ambiguous canonical hubbot_jobs database: multiple entries declare hubbot_jobs without hubbot-rust.db",
                {"candidates": [d["name"] for d in hubbot_candidates]},
            )
    if canonical_hubbot_spec is None:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest must include canonical hubbot-rust.db (or a database declaring hubbot_jobs) in databases[]",
            {"present_db_names": sorted(seen_db_names)},
        )

    canonical_hubbot_identity = _identity_from_dict(canonical_hubbot_spec["identity"])
    hubbot_db_path = canonical_hubbot_identity[0]

    # Verify BOTH manifest hubbot_db_path (if set) AND CLI --hubbot-db override (if set)
    # against the EXACT canonical (realpath, st_dev, st_ino) of backed-up hubbot-rust.db
    hubbot_override_checks: List[Tuple[str, Any]] = []
    if raw_manifest.get("hubbot_db_path") is not None:
        hubbot_override_checks.append(("manifest.hubbot_db_path", raw_manifest.get("hubbot_db_path")))
    if hubbot_db_override is not None:
        hubbot_override_checks.append(("cli.--hubbot-db", hubbot_db_override))

    for source_label, raw_hdb in hubbot_override_checks:
        hdb_str = _validate_non_empty_str(raw_hdb, source_label)
        hdb_path = Path(hdb_str)
        if not hdb_path.is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                source_label + " does not exist or is not a regular file: " + hdb_str,
                {"source": source_label, "hubbot_db_path": hdb_str},
            )
        try:
            override_identity = _file_canonical_identity(hdb_str)
        except OSError as exc:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Failed to resolve canonical identity for " + source_label + ": " + str(exc),
                {"source": source_label, "hubbot_db_path": hdb_str},
            )
        if override_identity != canonical_hubbot_identity:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Canonical identity mismatch for "
                + source_label
                + ": must match backed-up "
                + canonical_hubbot_spec["name"]
                + " (realpath, st_dev, st_ino)",
                {
                    "source": source_label,
                    "provided_path": hdb_str,
                    "provided_identity": _identity_to_dict(override_identity),
                    "canonical_db_name": canonical_hubbot_spec["name"],
                    "canonical_identity": _identity_to_dict(canonical_hubbot_identity),
                },
            )

    db_resolved_paths.add(hubbot_db_path)

    # 4. Validate files
    raw_files = raw_manifest.get("files")
    if not isinstance(raw_files, list) or len(raw_files) == 0:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'files' must be a non-empty list",
        )

    validated_files: List[Dict[str, Any]] = []
    dest_map: Dict[str, Dict[str, Any]] = {}
    for idx, entry in enumerate(raw_files):
        ctx = "files[" + str(idx) + "]"
        if not isinstance(entry, dict):
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                ctx + " must be an object",
            )
        src_str = _validate_non_empty_str(entry.get("src"), ctx + ".src")
        dest_str = _validate_non_empty_str(entry.get("dest"), ctx + ".dest")
        expected_sha = _validate_sha256_field(entry.get("expected_sha256"), ctx + ".expected_sha256")

        parsed_mode: Optional[int] = None
        if "mode" in entry and entry["mode"] is not None:
            parsed_mode = _parse_octal_mode(entry["mode"], ctx + ".mode")

        src_path = Path(src_str)
        if not src_path.is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Source file does not exist or is not a regular file: " + src_str,
                {"src": src_str, "dest": dest_str},
            )

        dest_path = Path(dest_str)
        dest_parent = dest_path.parent
        if not dest_parent.is_dir():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Destination parent directory does not exist: " + str(dest_parent),
                {"dest": dest_str, "parent": str(dest_parent)},
            )

        try:
            actual_sha, src_size = _sha256_file(src_path)
        except OSError as exc:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Unable to hash source file " + src_str + ": " + str(exc),
                {"src": src_str},
            )

        if actual_sha != expected_sha:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Source file SHA-256 mismatch for " + src_str,
                {
                    "src": src_str,
                    "dest": dest_str,
                    "expected_sha256": expected_sha,
                    "actual_sha256": actual_sha,
                },
            )

        canonical_dest = _canonical_path(dest_str)
        if canonical_dest in dest_map:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Duplicate destination path in manifest: " + dest_str,
                {"dest": dest_str},
            )
        if canonical_dest in db_resolved_paths:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Destination path may not target a production database file: " + dest_str,
                {"dest": dest_str, "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN},
            )

        file_spec = {
            "src": str(src_path.resolve()),
            "dest": canonical_dest,
            "expected_sha256": expected_sha,
            "size_bytes": src_size,
            "mode": parsed_mode,
        }
        validated_files.append(file_spec)
        dest_map[canonical_dest] = file_spec

    # 5. Validate exec_check (strict entrypoint alignment)
    raw_exec = raw_manifest.get("exec_check")
    if not isinstance(raw_exec, dict):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'exec_check' must be an object",
        )

    manifest_service = raw_exec.get("service")
    if manifest_service is not None:
        manifest_service = _validate_non_empty_str(manifest_service, "exec_check.service")

    if service_override is not None and service_override.strip():
        svc_override_clean = service_override.strip()
        if manifest_service is not None and manifest_service != svc_override_clean:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "CLI --service disagrees with manifest exec_check.service",
                {"cli_service": svc_override_clean, "manifest_service": manifest_service},
            )
        effective_service = svc_override_clean
    elif manifest_service is not None:
        effective_service = manifest_service
    else:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Missing service name in exec_check.service (and --service not provided)",
        )

    expected_exec_path_raw = _validate_non_empty_str(
        raw_exec.get("expected_executed_path"), "exec_check.expected_executed_path"
    )
    expected_exec_sha = _validate_sha256_field(
        raw_exec.get("expected_sha256"), "exec_check.expected_sha256"
    )
    canonical_exec_path = _canonical_path(expected_exec_path_raw)
    raw_unchanged_sha = raw_exec.get("unchanged_entrypoint_sha256")
    entrypoint_mode = "replaced"
    unchanged_entrypoint_sha: Optional[str] = None

    if canonical_exec_path in dest_map:
        if raw_unchanged_sha is not None:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "exec_check.unchanged_entrypoint_sha256 cannot be set when expected_executed_path is also in files[]",
                {"expected_executed_path": canonical_exec_path},
            )
        matched_file = dest_map[canonical_exec_path]
        if matched_file["expected_sha256"] != expected_exec_sha:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "exec_check.expected_sha256 does not match deployed file SHA-256 for " + canonical_exec_path,
                {
                    "expected_executed_path": canonical_exec_path,
                    "exec_check_sha256": expected_exec_sha,
                    "deployed_file_sha256": matched_file["expected_sha256"],
                },
            )
    else:
        if raw_unchanged_sha is None:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "exec_check.expected_executed_path is not in files[] and unchanged_entrypoint_sha256 was not provided: "
                + expected_exec_path_raw,
                {
                    "expected_executed_path": canonical_exec_path,
                    "deployed_dests": sorted(dest_map.keys()),
                },
            )
        unchanged_entrypoint_sha = _validate_sha256_field(
            raw_unchanged_sha, "exec_check.unchanged_entrypoint_sha256"
        )
        if unchanged_entrypoint_sha != expected_exec_sha:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "exec_check.unchanged_entrypoint_sha256 must match exec_check.expected_sha256",
                {
                    "expected_executed_path": canonical_exec_path,
                    "expected_sha256": expected_exec_sha,
                    "unchanged_entrypoint_sha256": unchanged_entrypoint_sha,
                },
            )
        entrypoint_file = Path(canonical_exec_path)
        if not entrypoint_file.is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Declared unchanged entrypoint does not exist on disk: " + canonical_exec_path,
                {"expected_executed_path": canonical_exec_path},
            )
        try:
            disk_entry_sha, _ = _sha256_file(entrypoint_file)
        except OSError as exc:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Failed to hash declared unchanged entrypoint " + canonical_exec_path + ": " + str(exc),
                {"expected_executed_path": canonical_exec_path},
            )
        if disk_entry_sha != unchanged_entrypoint_sha:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "On-disk unchanged entrypoint SHA-256 mismatch for " + canonical_exec_path,
                {
                    "expected_executed_path": canonical_exec_path,
                    "expected_sha256": unchanged_entrypoint_sha,
                    "actual_sha256": disk_entry_sha,
                },
            )
        entrypoint_mode = "unchanged_verified"

    # 6. Validate MANDATORY non-empty backup_extra_files
    raw_extra = raw_manifest.get("backup_extra_files")
    if not isinstance(raw_extra, list) or len(raw_extra) == 0:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'backup_extra_files' must be a non-empty list of existing file paths",
        )
    backup_extra_files: List[str] = []
    for idx, extra_path_raw in enumerate(raw_extra):
        extra_str = _validate_non_empty_str(
            extra_path_raw, "backup_extra_files[" + str(idx) + "]"
        )
        extra_path = Path(extra_str)
        if not extra_path.is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "backup_extra_files entry does not exist: " + extra_str,
                {"path": extra_str},
            )
        backup_extra_files.append(str(extra_path.resolve()))

    # 7. Validate MANDATORY min_free_bytes > 0
    if "min_free_bytes" not in raw_manifest or raw_manifest.get("min_free_bytes") is None:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'min_free_bytes' is required and must be a positive integer (> 0)",
        )
    raw_min_free = raw_manifest.get("min_free_bytes")
    if isinstance(raw_min_free, bool) or not isinstance(raw_min_free, int) or raw_min_free <= 0:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'min_free_bytes' must be a positive integer (> 0)",
            {"min_free_bytes": raw_min_free},
        )
    min_free_bytes = raw_min_free

    # 8. Validate MANDATORY non-empty health_url (http:// or https://)
    raw_health = health_url_override if health_url_override is not None else raw_manifest.get("health_url")
    if raw_health is None:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Missing required 'health_url' (must be provided in manifest or via --health-url)",
        )
    effective_health_url = _validate_http_url(raw_health, "health_url")

    # 9. Validate MANDATORY admission_fence (FAIL CLOSED if omitted or mode == "none" or unsupported)
    raw_fence = raw_manifest.get("admission_fence")
    if not isinstance(raw_fence, dict):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Manifest 'admission_fence' is mandatory in profile '"
            + profile
            + "' and must be an object with mode in "
            + ", ".join(ALLOWED_FENCE_MODES),
            {"profile": profile, "allowed_modes": list(ALLOWED_FENCE_MODES)},
        )

    fence_mode = _validate_non_empty_str(raw_fence.get("mode"), "admission_fence.mode")
    if fence_mode not in ALLOWED_FENCE_MODES:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "Unsupported or forbidden admission_fence.mode '"
            + fence_mode
            + "' (must be one of: "
            + ", ".join(ALLOWED_FENCE_MODES)
            + ")",
            {"mode": fence_mode, "allowed_modes": list(ALLOWED_FENCE_MODES)},
        )

    expected_live_hubbot_db_path: Optional[str] = None
    if raw_fence.get("expected_live_hubbot_db_path") is not None:
        exp_live_str = _validate_non_empty_str(
            raw_fence.get("expected_live_hubbot_db_path"),
            "admission_fence.expected_live_hubbot_db_path",
        )
        if not Path(exp_live_str).is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "admission_fence.expected_live_hubbot_db_path does not exist: " + exp_live_str,
                {"expected_live_hubbot_db_path": exp_live_str},
            )
        try:
            exp_live_identity = _file_canonical_identity(exp_live_str)
        except OSError as exc:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Failed to resolve canonical identity for admission_fence.expected_live_hubbot_db_path: " + str(exc),
                {"expected_live_hubbot_db_path": exp_live_str},
            )
        if exp_live_identity != canonical_hubbot_identity:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "admission_fence.expected_live_hubbot_db_path canonical identity mismatch with backed-up "
                + canonical_hubbot_spec["name"],
                {
                    "expected_live_hubbot_db_path": exp_live_str,
                    "provided_identity": _identity_to_dict(exp_live_identity),
                    "canonical_identity": _identity_to_dict(canonical_hubbot_identity),
                },
            )
        expected_live_hubbot_db_path = exp_live_str

    validated_fence: Dict[str, Any] = {
        "mode": fence_mode,
        "expected_live_hubbot_db_path": expected_live_hubbot_db_path,
    }
    fence_service = _validate_non_empty_str(
        raw_fence.get("fence_service"), "admission_fence.fence_service"
    )
    validated_fence["fence_service"] = fence_service
    validated_fence["stop_timeout_seconds"] = _validate_positive_timeout(
        raw_fence.get("stop_timeout_seconds"),
        "admission_fence.stop_timeout_seconds",
        DEFAULT_FENCE_SERVICE_TIMEOUT,
    )
    validated_fence["start_timeout_seconds"] = _validate_positive_timeout(
        raw_fence.get("start_timeout_seconds"),
        "admission_fence.start_timeout_seconds",
        DEFAULT_FENCE_SERVICE_TIMEOUT,
    )
    raw_fence_health = raw_fence.get("fence_health_url")
    if effective_service != fence_service:
        if raw_fence_health is None:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "Manifest 'admission_fence.fence_health_url' is required in profile '"
                + profile
                + "' when target_service ("
                + effective_service
                + ") != fence_service ("
                + fence_service
                + ")",
                {
                    "profile": profile,
                    "target_service": effective_service,
                    "fence_service": fence_service,
                    "field": "admission_fence.fence_health_url",
                },
            )
        validated_fence["fence_health_url"] = _validate_http_url(
            raw_fence_health, "admission_fence.fence_health_url"
        )
    elif raw_fence_health is not None:
        validated_fence["fence_health_url"] = _validate_http_url(
            raw_fence_health, "admission_fence.fence_health_url"
        )
    else:
        validated_fence["fence_health_url"] = None

    if raw_fence.get("fence_health_timeout_seconds") is not None:
        validated_fence["fence_health_timeout_seconds"] = _validate_positive_timeout(
            raw_fence.get("fence_health_timeout_seconds"),
            "admission_fence.fence_health_timeout_seconds",
            5.0,
        )
    if raw_fence.get("fence_health_retries") is not None:
        raw_fh_retries = raw_fence.get("fence_health_retries")
        if isinstance(raw_fh_retries, bool) or not isinstance(raw_fh_retries, int) or raw_fh_retries <= 0:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "admission_fence.fence_health_retries must be a positive integer (>= 1)",
                {"field": "admission_fence.fence_health_retries", "value": raw_fh_retries},
            )
        validated_fence["fence_health_retries"] = raw_fh_retries
    if raw_fence.get("fence_health_retry_delay_seconds") is not None:
        raw_fh_delay = raw_fence.get("fence_health_retry_delay_seconds")
        if isinstance(raw_fh_delay, bool) or not isinstance(raw_fh_delay, (int, float)) or float(raw_fh_delay) < 0.0:
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "admission_fence.fence_health_retry_delay_seconds must be a non-negative number (>= 0)",
                {"field": "admission_fence.fence_health_retry_delay_seconds", "value": raw_fh_delay},
            )
        validated_fence["fence_health_retry_delay_seconds"] = float(raw_fh_delay)

    return {
        "profile": profile,
        "manifest_path": str(manifest_path.resolve()),
        "required_db_names": required_db_names,
        "databases": validated_dbs,
        "forbidden_db_paths": sorted(db_resolved_paths),
        "files": validated_files,
        "exec_check": {
            "service": effective_service,
            "expected_executed_path": canonical_exec_path,
            "expected_sha256": expected_exec_sha,
            "entrypoint_mode": entrypoint_mode,
            "unchanged_entrypoint_sha256": unchanged_entrypoint_sha,
        },
        "backup_extra_files": backup_extra_files,
        "hubbot_db_path": hubbot_db_path,
        "canonical_hubbot_db_name": canonical_hubbot_spec["name"],
        "canonical_hubbot_identity": _identity_to_dict(canonical_hubbot_identity),
        "admission_fence": validated_fence,
        "min_free_bytes": min_free_bytes,
        "health_url": effective_health_url,
    }


def _nearest_existing_dir(path: Path) -> Path:
    curr = path
    while not curr.exists():
        parent = curr.parent
        if parent == curr:
            break
        curr = parent
    return curr


def _run_systemctl(
    systemctl_bin: str,
    args: Sequence[str],
    timeout: float = 60.0,
) -> subprocess.CompletedProcess:
    cmd = [systemctl_bin] + list(args)
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        timeout=timeout,
    )


def _is_script_runtime(binary_path: str) -> bool:
    base = os.path.basename(binary_path).lower()
    if base in SCRIPT_RUNTIMES:
        return True
    if PYTHON_BIN_RE.match(base) is not None:
        return True
    return False


def _strip_systemd_exec_prefix(token: str) -> str:
    """Strip systemd ExecStart prefixes (-, @, +, !, :) when parsing plain command lines."""
    idx = 0
    while idx < len(token) and token[idx] in ("-", "@", "+", "!", ":"):
        idx += 1
    return token[idx:]


def _parse_systemd_execstart_argv(exec_start_raw: str) -> List[str]:
    """Parse `systemctl show -p ExecStart --value <service>` into an argv token list."""
    lines = [ln.strip() for ln in exec_start_raw.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("Empty ExecStart property from systemctl show")
    if len(lines) > 1:
        raise ValueError(
            "Multiple ExecStart entries detected (" + str(len(lines)) + "); expected single unambiguous entrypoint"
        )
    entry = lines[0]

    if entry.startswith("{") and entry.endswith("}"):
        inner = entry[1:-1].strip()
        fields = [part.strip() for part in inner.split(" ; ") if part.strip()]
        path_val: Optional[str] = None
        argv_raw: Optional[str] = None
        for field in fields:
            if field.startswith("path="):
                path_val = field[len("path="):].strip()
            elif field.startswith("argv[]="):
                argv_raw = field[len("argv[]="):].strip()

        if argv_raw:
            argv = shlex.split(argv_raw)
            if not argv:
                raise ValueError("Empty argv[] in systemd ExecStart")
            if path_val:
                if _is_script_runtime(path_val) and not _is_script_runtime(argv[0]):
                    argv = [path_val] + argv[1:]
                elif not os.path.isabs(argv[0]) and os.path.isabs(path_val):
                    argv = [path_val] + argv[1:]
            return argv

        if path_val:
            return [path_val]

        raise ValueError("Structured systemd ExecStart missing both argv[] and path")

    tokens = shlex.split(entry)
    if not tokens:
        raise ValueError("Empty ExecStart command")
    cleaned_first = _strip_systemd_exec_prefix(tokens[0])
    if not cleaned_first:
        raise ValueError("ExecStart executable empty after stripping systemd prefixes")
    tokens[0] = cleaned_first
    return tokens


def _resolve_executed_path_from_cmdline(cmdline: Sequence[str], cwd: str) -> str:
    """Deterministically extract the actual executed binary or script path from argv + cwd."""
    args = [a for a in cmdline if a != ""]
    if not args:
        raise ValueError("Empty cmdline")

    idx = 0
    # Unwrap leading `env` wrapper if present
    if os.path.basename(args[idx]).lower() == "env":
        idx += 1
        while idx < len(args):
            tok = args[idx]
            if tok == "--":
                idx += 1
                break
            if tok in ("-u", "--unset", "-C", "--chdir"):
                idx += 2
                continue
            if tok.startswith("-"):
                idx += 1
                continue
            if ENV_ASSIGN_RE.match(tok):
                idx += 1
                continue
            break

    if idx >= len(args):
        raise ValueError("No executable found after env wrapper in cmdline")

    exe = args[idx]
    target: Optional[str] = None
    if _is_script_runtime(exe):
        runtime_base = os.path.basename(exe).lower()
        pos = idx + 1
        if runtime_base in ("bun", "deno") and pos < len(args) and args[pos] == "run":
            pos += 1
        while pos < len(args):
            tok = args[pos]
            if tok == "--":
                pos += 1
                if pos < len(args):
                    target = args[pos]
                break
            if tok in INLINE_CODE_FLAGS:
                raise ValueError("Inline eval flag in runtime cmdline has no script file: " + tok)
            if tok.startswith("-"):
                if "=" in tok:
                    pos += 1
                    continue
                if tok in RUNTIME_VALUE_FLAGS:
                    pos += 2
                    continue
                pos += 1
                continue
            target = tok
            break
        if not target:
            raise ValueError("Could not locate executed script argument in runtime cmdline")
    else:
        target = exe

    if os.path.isabs(target):
        return os.path.realpath(target)
    return os.path.realpath(os.path.join(cwd, target))


def _read_proc_cmdline_and_cwd(
    proc_root: Path,
    pid: int,
    stage: str = STAGE_POST_VERIFY,
    exit_code: int = EXIT_POST_VERIFY,
) -> Tuple[List[str], str]:
    pid_dir = proc_root / str(pid)
    cmdline_path = pid_dir / "cmdline"
    cwd_path = pid_dir / "cwd"

    if not cmdline_path.is_file():
        raise DeployStageError(
            stage,
            exit_code,
            "Missing proc cmdline file: " + str(cmdline_path),
            {"pid": pid, "cmdline_path": str(cmdline_path)},
        )

    try:
        raw_cmdline = cmdline_path.read_bytes()
    except OSError as exc:
        raise DeployStageError(
            stage,
            exit_code,
            "Failed to read proc cmdline: " + str(exc),
            {"pid": pid, "cmdline_path": str(cmdline_path)},
        )

    parts = [chunk.decode("utf-8", errors="replace") for chunk in raw_cmdline.split(b"\x00") if chunk]
    if not parts:
        raise DeployStageError(
            stage,
            exit_code,
            "Empty proc cmdline for PID " + str(pid),
            {"pid": pid, "cmdline_path": str(cmdline_path)},
        )

    try:
        if os.path.islink(str(cwd_path)):
            cwd_val = os.readlink(str(cwd_path))
        elif cwd_path.is_file():
            cwd_val = cwd_path.read_text(encoding="utf-8").strip()
        else:
            raise OSError("proc cwd is neither symlink nor file: " + str(cwd_path))
    except OSError as exc:
        raise DeployStageError(
            stage,
            exit_code,
            "Failed to read proc cwd for PID " + str(pid) + ": " + str(exc),
            {"pid": pid, "cwd_path": str(cwd_path)},
        )

    if not cwd_val:
        raise DeployStageError(
            stage,
            exit_code,
            "Empty proc cwd for PID " + str(pid),
            {"pid": pid, "cwd_path": str(cwd_path)},
        )

    return parts, cwd_val


def _verify_live_systemd_execstart_preflight(
    plan: Dict[str, Any],
    systemctl_bin: str,
    proc_root: Path,
) -> Dict[str, Any]:
    """Query systemd ExecStart (and live /proc/<MainPID> if active) BEFORE any write or restart."""
    exec_check = plan["exec_check"]
    service = exec_check["service"]
    expected_exec_path = os.path.realpath(exec_check["expected_executed_path"])

    # 1. Query actual unit ExecStart via `systemctl show -p ExecStart --value <service>`
    try:
        exec_proc = _run_systemctl(
            systemctl_bin,
            ["show", "-p", "ExecStart", "--value", service],
            timeout=30.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query systemd ExecStart for " + service + ": " + str(exc),
            {"service": service, "systemctl_bin": systemctl_bin},
        )
    if exec_proc.returncode != 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "systemctl show -p ExecStart --value failed for " + service + " (rc=" + str(exec_proc.returncode) + ")",
            {"service": service, "returncode": exec_proc.returncode, "stderr": exec_proc.stderr.strip()},
        )
    exec_start_raw = exec_proc.stdout.strip()
    if not exec_start_raw:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Empty ExecStart returned by systemd for service " + service,
            {"service": service},
        )

    # 2. Query WorkingDirectory for resolving relative script arguments in ExecStart
    try:
        wd_proc = _run_systemctl(
            systemctl_bin,
            ["show", "-p", "WorkingDirectory", "--value", service],
            timeout=30.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query systemd WorkingDirectory for " + service + ": " + str(exc),
            {"service": service, "systemctl_bin": systemctl_bin},
        )
    if wd_proc.returncode != 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "systemctl show -p WorkingDirectory --value failed for " + service + " (rc=" + str(wd_proc.returncode) + ")",
            {"service": service, "returncode": wd_proc.returncode, "stderr": wd_proc.stderr.strip()},
        )
    working_dir_raw = wd_proc.stdout.strip()
    effective_wd = working_dir_raw if working_dir_raw else "/"

    try:
        exec_argv = _parse_systemd_execstart_argv(exec_start_raw)
        actual_systemd_exec_path = _resolve_executed_path_from_cmdline(exec_argv, effective_wd)
    except ValueError as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to parse executed path from systemd ExecStart for " + service + ": " + str(exc),
            {
                "service": service,
                "exec_start": exec_start_raw,
                "working_directory": working_dir_raw,
            },
        )

    if actual_systemd_exec_path != expected_exec_path:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Pre-deploy systemd ExecStart path mismatch for "
            + service
            + ": systemd runs "
            + actual_systemd_exec_path
            + " but manifest expects "
            + expected_exec_path,
            {
                "service": service,
                "exec_start": exec_start_raw,
                "working_directory": working_dir_raw,
                "actual_systemd_executed_path": actual_systemd_exec_path,
                "expected_executed_path": expected_exec_path,
            },
        )

    # 3. Strictly require target_service to be `active` initially (fail-closed on inactive/activating/deactivating/reloading/failed/unknown)
    #    and verify live /proc/<MainPID>/cmdline + /proc/<MainPID>/cwd.
    try:
        active_proc = _run_systemctl(systemctl_bin, ["is-active", service], timeout=30.0)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query systemctl is-active for " + service + ": " + str(exc),
            {"service": service, "target_service": service},
        )

    active_state = active_proc.stdout.strip() or "unknown"
    if active_proc.returncode != 0 or active_state != "active":
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Pre-deploy target_service "
            + service
            + " is not strictly active (state="
            + active_state
            + ", rc="
            + str(active_proc.returncode)
            + ")",
            {
                "service": service,
                "target_service": service,
                "target_initial_state": active_state,
                "returncode": active_proc.returncode,
                "stderr": active_proc.stderr.strip(),
            },
        )

    try:
        pid_proc = _run_systemctl(
            systemctl_bin,
            ["show", "-p", "MainPID", "--value", service],
            timeout=30.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query MainPID for active service " + service + ": " + str(exc),
            {"service": service},
        )
    if pid_proc.returncode != 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "systemctl show -p MainPID --value failed for " + service,
            {"service": service, "returncode": pid_proc.returncode, "stderr": pid_proc.stderr.strip()},
        )
    raw_pid = pid_proc.stdout.strip()
    if not raw_pid.isdigit() or int(raw_pid) <= 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Active service " + service + " returned invalid MainPID: " + raw_pid,
            {"service": service, "MainPID": raw_pid},
        )
    main_pid = int(raw_pid)
    cmdline, cwd = _read_proc_cmdline_and_cwd(
        proc_root,
        main_pid,
        stage=STAGE_PREFLIGHT_CHECKS,
        exit_code=EXIT_PREFLIGHT_CHECKS,
    )
    try:
        live_proc_exec_path = _resolve_executed_path_from_cmdline(cmdline, cwd)
    except ValueError as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to resolve executed path from active /proc/" + str(main_pid) + "/cmdline: " + str(exc),
            {"service": service, "pid": main_pid, "cmdline": cmdline, "cwd": cwd},
        )
    if live_proc_exec_path != expected_exec_path:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Pre-deploy active process executes unexpected path: "
            + live_proc_exec_path
            + " (expected "
            + expected_exec_path
            + ")",
            {
                "service": service,
                "pid": main_pid,
                "cmdline": cmdline,
                "cwd": cwd,
                "actual_proc_executed_path": live_proc_exec_path,
                "expected_executed_path": expected_exec_path,
            },
        )
    live_proc_info: Dict[str, Any] = {
        "main_pid": main_pid,
        "cmdline": cmdline,
        "cwd": cwd,
        "actual_proc_executed_path": live_proc_exec_path,
    }

    return {
        "service": service,
        "exec_start": exec_start_raw,
        "working_directory": working_dir_raw,
        "actual_systemd_executed_path": actual_systemd_exec_path,
        "expected_executed_path": expected_exec_path,
        "service_active_state": active_state,
        "target_initial_state": active_state,
        "live_proc_check": live_proc_info,
    }


def stage_preflight_checks(
    plan: Dict[str, Any],
    backup_root: Path,
    systemctl_bin: str,
    proc_root: Path,
) -> Dict[str, Any]:
    """Stage 2: Disk space, pre-deploy systemd ExecStart (+ active /proc), live DB required_tables, and hubbot_jobs."""
    preflight_info: Dict[str, Any] = {
        "disk_checks": [],
        "systemd_execstart_check": None,
        "live_db_table_checks": [],
        "in_flight_jobs": [],
    }

    # 1. Disk free space check (guaranteed > 0 by Stage 1)
    min_free_bytes = int(plan["min_free_bytes"])
    check_targets: List[Tuple[str, Path]] = [
        ("backup_root", _nearest_existing_dir(backup_root)),
    ]
    seen_parents: Set[str] = set()
    for f_spec in plan["files"]:
        parent_dir = Path(f_spec["dest"]).parent
        parent_key = str(parent_dir.resolve())
        if parent_key not in seen_parents:
            seen_parents.add(parent_key)
            check_targets.append(("dest_parent:" + parent_key, parent_dir))

    for label, target_dir in check_targets:
        try:
            usage = shutil.disk_usage(str(target_dir))
        except OSError as exc:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Failed to query disk usage for " + str(target_dir) + ": " + str(exc),
                {"target": str(target_dir), "label": label},
            )
        preflight_info["disk_checks"].append(
            {
                "label": label,
                "path": str(target_dir),
                "free_bytes": usage.free,
                "min_free_bytes": min_free_bytes,
            }
        )
        if usage.free < min_free_bytes:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Insufficient free disk space on " + str(target_dir),
                {
                    "label": label,
                    "path": str(target_dir),
                    "free_bytes": usage.free,
                    "min_free_bytes": min_free_bytes,
                },
            )

    # 2. Pre-deploy live systemd ExecStart + active /proc/<MainPID> verification
    preflight_info["systemd_execstart_check"] = _verify_live_systemd_execstart_preflight(
        plan=plan,
        systemctl_bin=systemctl_bin,
        proc_root=proc_root,
    )

    # 3. Verify required_tables exist in every LIVE SQLite DB before touching anything
    for db_spec in plan["databases"]:
        db_name = db_spec["name"]
        db_path = Path(db_spec["path"])
        conn: Optional[sqlite3.Connection] = None
        verified_tables: List[str] = []
        try:
            conn = _open_sqlite_readonly(db_path)
            for table_name in db_spec["required_tables"]:
                row = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                    (table_name,),
                ).fetchone()
                if row is None:
                    raise DeployStageError(
                        STAGE_PREFLIGHT_CHECKS,
                        EXIT_PREFLIGHT_CHECKS,
                        "Live DB missing required table '" + table_name + "' in " + db_name,
                        {
                            "db_name": db_name,
                            "path": str(db_path),
                            "missing_table": table_name,
                        },
                    )
                verified_tables.append(table_name)
        except DeployStageError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Failed to verify required_tables on live DB " + db_name + ": " + str(exc),
                {"db_name": db_name, "path": str(db_path)},
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
        preflight_info["live_db_table_checks"].append(
            {
                "name": db_name,
                "path": str(db_path),
                "verified_tables": verified_tables,
            }
        )

    # 4. Canonical identity & live service DB identity verification
    canonical_hubbot_identity = _identity_from_dict(plan["canonical_hubbot_identity"])
    hubbot_db_path_str = str(plan["hubbot_db_path"])
    try:
        live_hubbot_identity = _file_canonical_identity(hubbot_db_path_str)
    except OSError as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to re-verify canonical identity of hubbot DB " + hubbot_db_path_str + ": " + str(exc),
            {"hubbot_db_path": hubbot_db_path_str},
        )
    if live_hubbot_identity != canonical_hubbot_identity:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Canonical hubbot DB identity changed between Stage 1 and Stage 2",
            {
                "expected_identity": _identity_to_dict(canonical_hubbot_identity),
                "actual_identity": _identity_to_dict(live_hubbot_identity),
            },
        )

    fence_cfg = plan["admission_fence"]
    profile_name = str(plan.get("profile", DEFAULT_PROFILE))
    require_resolved_live_env = profile_name == "a1"
    live_service_db_check: Dict[str, Any] = {
        "canonical_identity": _identity_to_dict(canonical_hubbot_identity),
        "environment_checked": False,
        "environment_file_checked": False,
        "environment_file_hubbot_db_path": None,
        "resolved_hubbot_db_path": None,
        "resolved_hubbot_db_source": None,
        "fence_service_env": None,
        "expected_live_hubbot_db_path": fence_cfg.get("expected_live_hubbot_db_path"),
        "target_service_db_check": None,
    }

    if fence_cfg.get("expected_live_hubbot_db_path"):
        exp_live_path = str(fence_cfg["expected_live_hubbot_db_path"])
        try:
            exp_live_id = _file_canonical_identity(exp_live_path)
        except OSError as exc:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Failed to verify expected_live_hubbot_db_path " + exp_live_path + ": " + str(exc),
                {"expected_live_hubbot_db_path": exp_live_path},
            )
        if exp_live_id != canonical_hubbot_identity:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "expected_live_hubbot_db_path canonical identity mismatch with backed-up hubbot-rust.db",
                {
                    "expected_live_hubbot_db_path": exp_live_path,
                    "actual_identity": _identity_to_dict(exp_live_id),
                    "canonical_identity": _identity_to_dict(canonical_hubbot_identity),
                },
            )

    fence_service = str(fence_cfg.get("fence_service") or "")
    fence_env_hubbot_db_val: Optional[str] = None
    fence_env_meta: Optional[Dict[str, Any]] = None
    fence_resolved_identity: Optional[Dict[str, Any]] = None

    if fence_cfg["mode"] == "quiesce_service":
        env_hubbot_db_val, fence_env_meta = _resolve_systemd_unit_env_var(
            systemctl_bin=systemctl_bin,
            service=fence_service,
            var_name="HUBBOT_DB_PATH",
        )
        fence_env_hubbot_db_val = env_hubbot_db_val
        live_service_db_check["environment_checked"] = True
        live_service_db_check["environment_file_checked"] = True
        live_service_db_check["fence_service_env"] = fence_env_meta

        if env_hubbot_db_val is None or not env_hubbot_db_val.strip():
            if require_resolved_live_env:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live fence_service "
                    + fence_service
                    + " HUBBOT_DB_PATH is unresolved/empty in systemd Environment and EnvironmentFiles (required in --profile a1)",
                    {
                        "profile": profile_name,
                        "fence_service": fence_service,
                        "env_var": "HUBBOT_DB_PATH",
                        "resolved_hubbot_db_path": env_hubbot_db_val,
                        "resolved_source": fence_env_meta["resolved_source"],
                        "environment_files": fence_env_meta["environment_files"],
                    },
                )
        else:
            live_service_db_check["environment_file_hubbot_db_path"] = env_hubbot_db_val
            live_service_db_check["resolved_hubbot_db_path"] = env_hubbot_db_val
            live_service_db_check["resolved_hubbot_db_source"] = fence_env_meta["resolved_source"]
            if not Path(env_hubbot_db_val).is_file():
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live fence_service HUBBOT_DB_PATH does not exist: " + env_hubbot_db_val,
                    {
                        "fence_service": fence_service,
                        "resolved_hubbot_db_path": env_hubbot_db_val,
                        "resolved_source": fence_env_meta["resolved_source"],
                        "environment_file_hubbot_db_path": env_hubbot_db_val,
                    },
                )
            try:
                env_db_id = _file_canonical_identity(env_hubbot_db_val)
            except OSError as exc:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Failed to resolve canonical identity for live fence_service HUBBOT_DB_PATH: " + str(exc),
                    {
                        "fence_service": fence_service,
                        "resolved_hubbot_db_path": env_hubbot_db_val,
                        "resolved_source": fence_env_meta["resolved_source"],
                        "environment_file_hubbot_db_path": env_hubbot_db_val,
                    },
                )
            if env_db_id != canonical_hubbot_identity:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live fence_service HUBBOT_DB_PATH canonical identity mismatch with backed-up "
                    + str(plan["canonical_hubbot_db_name"]),
                    {
                        "fence_service": fence_service,
                        "resolved_hubbot_db_path": env_hubbot_db_val,
                        "resolved_source": fence_env_meta["resolved_source"],
                        "environment_file_hubbot_db_path": env_hubbot_db_val,
                        "live_service_identity": _identity_to_dict(env_db_id),
                        "canonical_identity": _identity_to_dict(canonical_hubbot_identity),
                    },
                )
            fence_resolved_identity = {
                "service": fence_service,
                "env_var": "HUBBOT_DB_PATH",
                "resolved_path": env_hubbot_db_val,
                "identity": _identity_to_dict(env_db_id),
            }

    target_service = str(plan["exec_check"]["service"])
    target_equals_fence = bool(fence_service) and (target_service == fence_service)
    target_resolved_identity: Optional[Dict[str, Any]] = None

    if target_equals_fence:
        target_service_db_check: Dict[str, Any] = {
            "target_service": target_service,
            "same_as_fence_service": True,
            "env_var": "HUBBOT_DB_PATH",
            "environment_checked": True,
            "environment_file_checked": True,
            "target_service_env": fence_env_meta,
            "resolved_hubbot_db_path": fence_env_hubbot_db_val,
            "resolved_hubbot_db_source": (
                fence_env_meta["resolved_source"] if fence_env_meta is not None else None
            ),
            "resolved_peers_db_path": None,
            "resolved_peers_db_source": None,
            "canonical_identity": _identity_to_dict(canonical_hubbot_identity),
        }
        if fence_resolved_identity is not None:
            target_resolved_identity = {
                "service": target_service,
                "env_var": "HUBBOT_DB_PATH",
                "resolved_path": fence_resolved_identity["resolved_path"],
                "identity": dict(fence_resolved_identity["identity"]),
            }
    else:
        peers_db_spec: Optional[Dict[str, Any]] = None
        for db_spec in plan["databases"]:
            if db_spec["name"] == "peers.db":
                peers_db_spec = db_spec
                break

        env_peers_db_val, target_env_meta = _resolve_systemd_unit_env_var(
            systemctl_bin=systemctl_bin,
            service=target_service,
            var_name="CLAUDE_PEERS_DB",
        )
        target_service_db_check = {
            "target_service": target_service,
            "same_as_fence_service": False,
            "env_var": "CLAUDE_PEERS_DB",
            "environment_checked": True,
            "environment_file_checked": True,
            "target_service_env": target_env_meta,
            "resolved_peers_db_path": env_peers_db_val,
            "resolved_peers_db_source": target_env_meta["resolved_source"],
            "canonical_identity": (
                peers_db_spec["identity"] if peers_db_spec is not None else None
            ),
        }
        if env_peers_db_val is None or not env_peers_db_val.strip():
            if require_resolved_live_env:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live target_service "
                    + target_service
                    + " CLAUDE_PEERS_DB is unresolved/empty in systemd Environment and EnvironmentFiles (required in --profile a1)",
                    {
                        "profile": profile_name,
                        "target_service": target_service,
                        "env_var": "CLAUDE_PEERS_DB",
                        "resolved_peers_db_path": env_peers_db_val,
                        "resolved_source": target_env_meta["resolved_source"],
                        "environment_files": target_env_meta["environment_files"],
                    },
                )
        else:
            if peers_db_spec is None:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live target_service defines CLAUDE_PEERS_DB but peers.db is not in manifest databases[]",
                    {
                        "target_service": target_service,
                        "resolved_peers_db_path": env_peers_db_val,
                        "resolved_source": target_env_meta["resolved_source"],
                    },
                )
            canonical_peers_identity = _identity_from_dict(peers_db_spec["identity"])
            try:
                live_peers_identity = _file_canonical_identity(str(peers_db_spec["path"]))
            except OSError as exc:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Failed to re-verify canonical identity of peers DB "
                    + str(peers_db_spec["path"])
                    + ": "
                    + str(exc),
                    {"peers_db_path": str(peers_db_spec["path"])},
                )
            if live_peers_identity != canonical_peers_identity:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Canonical peers DB identity changed between Stage 1 and Stage 2",
                    {
                        "expected_identity": _identity_to_dict(canonical_peers_identity),
                        "actual_identity": _identity_to_dict(live_peers_identity),
                    },
                )
            if not Path(env_peers_db_val).is_file():
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live target_service CLAUDE_PEERS_DB does not exist: " + env_peers_db_val,
                    {
                        "target_service": target_service,
                        "resolved_peers_db_path": env_peers_db_val,
                        "resolved_source": target_env_meta["resolved_source"],
                    },
                )
            try:
                env_peers_id = _file_canonical_identity(env_peers_db_val)
            except OSError as exc:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Failed to resolve canonical identity for live target_service CLAUDE_PEERS_DB: " + str(exc),
                    {
                        "target_service": target_service,
                        "resolved_peers_db_path": env_peers_db_val,
                        "resolved_source": target_env_meta["resolved_source"],
                    },
                )
            if env_peers_id != canonical_peers_identity:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Live target_service CLAUDE_PEERS_DB canonical identity mismatch with backed-up "
                    + str(peers_db_spec["name"]),
                    {
                        "target_service": target_service,
                        "resolved_peers_db_path": env_peers_db_val,
                        "resolved_source": target_env_meta["resolved_source"],
                        "live_service_identity": _identity_to_dict(env_peers_id),
                        "canonical_identity": _identity_to_dict(canonical_peers_identity),
                    },
                )
            target_resolved_identity = {
                "service": target_service,
                "env_var": "CLAUDE_PEERS_DB",
                "resolved_path": env_peers_db_val,
                "identity": _identity_to_dict(env_peers_id),
            }

    resolved_live_db_identities: Dict[str, Any] = {
        "fence_service": fence_resolved_identity,
        "target_service": target_resolved_identity,
    }
    live_service_db_check["target_service_db_check"] = target_service_db_check
    live_service_db_check["resolved_live_db_identities"] = resolved_live_db_identities
    preflight_info["live_service_db_check"] = live_service_db_check
    preflight_info["resolved_live_db_identities"] = resolved_live_db_identities

    # 4b. Pre-deploy existing SHA-256 of each files[].dest on disk
    pre_deploy_target_file_hashes: Dict[str, Optional[str]] = {}
    for f_spec in plan["files"]:
        dest_str = str(f_spec["dest"])
        dest_path = Path(dest_str)
        if dest_path.exists():
            if not dest_path.is_file():
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Pre-deploy target path exists but is not a regular file: " + dest_str,
                    {"dest": dest_str},
                )
            try:
                dest_sha, _ = _sha256_file(dest_path)
            except OSError as exc:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "Failed to hash pre-deploy target file " + dest_str + ": " + str(exc),
                    {"dest": dest_str},
                )
            pre_deploy_target_file_hashes[dest_str] = dest_sha
        else:
            pre_deploy_target_file_hashes[dest_str] = None
    preflight_info["pre_deploy_target_file_hashes"] = pre_deploy_target_file_hashes

    # 5. Pre-fence active hubbot_jobs check across EVERY DB in databases[] containing hubbot_jobs
    in_flight = _check_all_dbs_for_active_hubbot_jobs(
        plan=plan,
        stage=STAGE_PREFLIGHT_CHECKS,
        exit_code=EXIT_PREFLIGHT_CHECKS,
    )
    preflight_info["in_flight_jobs"] = in_flight
    if len(in_flight) > 0:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Aborting deploy: active in-flight hubbot_jobs detected (" + str(len(in_flight)) + ")",
            {"hubbot_db_path": hubbot_db_path_str, "in_flight_jobs": in_flight},
        )

    # 6. Pre-deploy read-only continuity snapshot (waiting_jobs + hubbot_pending_report_inbox)
    preflight_info["hubbot_continuity_pre"] = _snapshot_hubbot_continuity(
        hubbot_db_path=hubbot_db_path_str,
        stage=STAGE_PREFLIGHT_CHECKS,
        exit_code=EXIT_PREFLIGHT_CHECKS,
    )

    return preflight_info


class _AdmissionFence(object):
    """Continuous quiesce_service + SQLite BEGIN IMMEDIATE admission/claim fence.

    Held from post-Stage-2 through Stage 6 post_verify:
    - Strict systemd state allowlist:
      - Pre-stop: `fence_service` MUST be strictly `active` (otherwise fail closed rc=21,
        NEVER calling `systemctl stop`).
      - Post-stop & ALL intermediate checkpoints (`before_apply`, `before_file_swap`,
        `before_restart`): `fence_service` MUST be strictly `inactive` (never `!= "active"`).
    - DB-level write-claim fence: holds `BEGIN IMMEDIATE` on canonical `hubbot-rust.db`,
      blocking any concurrent writer (`SQLITE_BUSY` / `database is locked`) while
      allowing concurrent readers (`src_conn.backup(dst_conn)` in both DELETE and WAL).
    - Always releases via `ROLLBACK` + close (0 bytes written to live DB), restores
      `fence_service` via `systemctl start`, verifies `is-active == "active"`, AND
      polls `fence_health_url` for HTTP 200 readiness before reporting recovery OK.
    """

    def __init__(
        self,
        plan: Dict[str, Any],
        systemctl_bin: str,
        state: Dict[str, Any],
        fault_hook: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        health_timeout: float = 5.0,
        health_retries: int = 3,
        health_retry_delay: float = 0.5,
    ) -> None:
        self.plan = plan
        self.systemctl_bin = systemctl_bin
        self.state = state
        self.fault_hook = fault_hook
        self.cfg = dict(plan["admission_fence"])
        self.mode = str(self.cfg["mode"])
        self.fence_service = str(self.cfg["fence_service"])
        self.fence_health_url: Optional[str] = self.cfg.get("fence_health_url")
        self.fence_health_timeout = float(
            self.cfg.get("fence_health_timeout_seconds", health_timeout)
        )
        self.fence_health_retries = int(
            self.cfg.get("fence_health_retries", health_retries)
        )
        self.fence_health_retry_delay = float(
            self.cfg.get("fence_health_retry_delay_seconds", health_retry_delay)
        )
        self.canonical_hubbot_db = str(plan["hubbot_db_path"])
        self.canonical_identity = _identity_from_dict(plan["canonical_hubbot_identity"])

        self.fence_conn: Optional[sqlite3.Connection] = None
        self.initial_data_version: Optional[int] = None
        self.fence_acquired = False
        self.dry_run_validated_only = False
        self.db_lock_released = False
        self.fence_initial_state: Optional[str] = None
        self.fence_service_was_active = False
        self.fence_service_stopped_by_deploy = False
        self.fence_service_restarted_by_deploy = False
        self.fence_stop_error: Optional[str] = None
        self.fence_recovery_attempted = False
        self.fence_recovery_ok: Optional[bool] = None
        self.fence_readiness_ok: Optional[bool] = None
        self.fence_health_result: Optional[Dict[str, Any]] = None
        self.fence_recovery_error: Optional[str] = None
        self.fence_service_final_state: Optional[str] = None
        self.manual_action_required = False
        self.health_verified_under_fence = False
        self.assertions_passed: List[str] = []
        self.cleanup_actions: List[Dict[str, Any]] = []

    def _query_service_is_active(self, service: str) -> Tuple[int, str, str]:
        try:
            proc = _run_systemctl(self.systemctl_bin, ["is-active", service], timeout=30.0)
        except (OSError, subprocess.SubprocessError) as exc:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Failed to query systemctl is-active for " + service + ": " + str(exc),
                {"service": service, "fence_service": service},
            )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def _safe_query_service_state(self, service: str) -> Tuple[Optional[int], str, str]:
        """Best-effort, never-raising systemctl is-active probe for accurate state reporting."""
        try:
            proc = _run_systemctl(self.systemctl_bin, ["is-active", service], timeout=15.0)
        except (OSError, subprocess.SubprocessError) as exc:
            return None, "unknown", str(exc)
        st = proc.stdout.strip()
        if not st:
            st = "unknown"
        return proc.returncode, st, proc.stderr.strip()

    def _poll_fence_health_url(self) -> Tuple[bool, Optional[str], Dict[str, Any]]:
        """Poll fence_health_url with bounded retries/timeout requiring HTTP 200. Never raises."""
        assert self.fence_health_url is not None
        url = str(self.fence_health_url)
        attempts = max(1, int(self.fence_health_retries))
        last_error = ""
        last_status: Optional[int] = None
        for attempt in range(1, attempts + 1):
            try:
                req = urllib.request.Request(url, method="GET")
                with urllib.request.urlopen(req, timeout=self.fence_health_timeout) as resp:
                    status_code = int(resp.getcode())
                    last_status = status_code
                    if status_code == 200:
                        return True, None, {
                            "url": url,
                            "ok": True,
                            "status": status_code,
                            "attempts": attempt,
                        }
                    last_error = "Non-200 HTTP status: " + str(status_code)
            except urllib.error.HTTPError as exc:
                last_status = int(exc.code)
                last_error = "HTTP error " + str(exc.code) + ": " + str(exc.reason)
            except (urllib.error.URLError, OSError) as exc:
                last_error = str(exc)

            if attempt < attempts:
                time.sleep(max(0.0, self.fence_health_retry_delay))

        return False, last_error, {
            "url": url,
            "ok": False,
            "last_status": last_status,
            "attempts": attempts,
            "error": last_error,
        }

    def verify_initial_active(self) -> str:
        """Strictly require fence_service to be `active` pre-stop. Fail closed rc=21 otherwise (no stop)."""
        if self.mode != "quiesce_service":
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Unsupported admission_fence mode: " + self.mode,
                {"mode": self.mode},
            )
        rc_act, raw_state, act_err = self._query_service_is_active(self.fence_service)
        act_state = raw_state if raw_state else "unknown"
        self.fence_initial_state = act_state
        self.fence_service_final_state = act_state
        if rc_act != 0 or act_state != "active":
            err_msg = (
                "Pre-stop fence_service "
                + self.fence_service
                + " is not strictly active (initial_state="
                + act_state
                + ", rc="
                + str(rc_act)
                + "); refusing to call systemctl stop"
            )
            self.fence_stop_error = err_msg
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                err_msg,
                {
                    "fence_service": self.fence_service,
                    "fence_initial_state": act_state,
                    "fence_service_final_state": act_state,
                    "returncode": rc_act,
                    "stderr": act_err,
                    "fence_stop_error": err_msg,
                },
            )
        self.fence_service_was_active = True
        return "active"

    def _attempt_start_fence_service(self) -> Tuple[bool, Optional[str], str]:
        """Start fence_service, verify is-active == 'active', AND poll fence_health_url == HTTP 200."""
        self.fence_recovery_attempted = True
        start_timeout = float(self.cfg.get("start_timeout_seconds", DEFAULT_FENCE_SERVICE_TIMEOUT))
        start_ok = False
        start_err: Optional[str] = None

        try:
            proc = _run_systemctl(
                self.systemctl_bin,
                ["start", self.fence_service],
                timeout=start_timeout,
            )
            if proc.returncode == 0:
                start_ok = True
            else:
                stderr_clean = proc.stderr.strip()
                start_err = (
                    "systemctl start failed for fence_service "
                    + self.fence_service
                    + " (rc="
                    + str(proc.returncode)
                    + ")"
                )
                if stderr_clean:
                    start_err = start_err + ": " + stderr_clean
        except (OSError, subprocess.SubprocessError) as exc:
            start_err = "Failed to start fence_service " + self.fence_service + ": " + str(exc)

        rc_act, state_after, err_after = self._safe_query_service_state(self.fence_service)
        self.fence_service_final_state = state_after

        if not (start_ok and rc_act == 0 and state_after == "active"):
            if start_err is None:
                start_err = (
                    "fence_service "
                    + self.fence_service
                    + " is not strictly active after systemctl start (state="
                    + state_after
                    + ")"
                )
                if err_after:
                    start_err = start_err + ": " + err_after
            self.fence_service_restarted_by_deploy = False
            self.fence_recovery_ok = False
            self.fence_readiness_ok = False
            self.fence_recovery_error = start_err
            self.manual_action_required = True
            return False, start_err, state_after

        if self.fence_health_url is not None:
            readiness_ok, readiness_err, health_res = self._poll_fence_health_url()
            self.fence_health_result = health_res
            if not readiness_ok:
                full_err = (
                    "fence_service "
                    + self.fence_service
                    + " is active after systemctl start, but fence_health_url readiness failed ("
                    + str(self.fence_health_url)
                    + "): "
                    + str(readiness_err)
                )
                self.fence_service_restarted_by_deploy = False
                self.fence_recovery_ok = False
                self.fence_readiness_ok = False
                self.fence_recovery_error = full_err
                self.manual_action_required = True
                return False, full_err, "active"

        self.fence_readiness_ok = True
        self.fence_service_restarted_by_deploy = True
        self.fence_recovery_ok = True
        self.fence_recovery_error = None
        self.manual_action_required = False
        return True, None, "active"

    def _maybe_run_before_fence_acquire_hook(self) -> None:
        if self.fault_hook is not None:
            self.fault_hook(
                "before_fence_acquire",
                {
                    "canonical_hubbot_db": self.canonical_hubbot_db,
                    "mode": self.mode,
                    "fence_service": self.fence_service,
                },
            )
        env_val = os.environ.get(FAULT_INJECT_ENV, "").strip()
        if env_val == "insert_running_job_before_fence_acquire":
            inj_conn = sqlite3.connect(self.canonical_hubbot_db, timeout=5.0)
            try:
                inj_conn.execute(
                    "INSERT INTO hubbot_jobs (title, status) VALUES ('injected-prefence-race', 'running')"
                )
                inj_conn.commit()
            finally:
                inj_conn.close()

    def acquire(self) -> Dict[str, Any]:
        """Verify fence_service strictly active, stop to strictly inactive, acquire BEGIN IMMEDIATE."""
        # Step 1: Strictly require fence_service == "active" BEFORE calling systemctl stop
        self.verify_initial_active()

        stop_timeout = float(self.cfg.get("stop_timeout_seconds", DEFAULT_FENCE_SERVICE_TIMEOUT))
        try:
            stop_proc = _run_systemctl(
                self.systemctl_bin,
                ["stop", self.fence_service],
                timeout=stop_timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            err_msg = "Failed to stop fence_service " + self.fence_service + ": " + str(exc)
            self.fence_stop_error = err_msg
            rc_after, state_after, err_after = self._safe_query_service_state(self.fence_service)
            self.fence_service_final_state = state_after
            # Only attempt recovery in finally if the failed/timed-out stop left the service non-active
            if rc_after == 0 and state_after == "active":
                self.fence_service_stopped_by_deploy = False
            else:
                self.fence_service_stopped_by_deploy = True
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                err_msg,
                {
                    "fence_service": self.fence_service,
                    "fence_initial_state": self.fence_initial_state,
                    "fence_stop_error": err_msg,
                    "fence_service_final_state": state_after,
                    "stderr": err_after,
                },
            )

        if stop_proc.returncode != 0:
            stderr_clean = stop_proc.stderr.strip()
            err_msg = (
                "systemctl stop failed for fence_service "
                + self.fence_service
                + " (rc="
                + str(stop_proc.returncode)
                + ")"
            )
            if stderr_clean:
                err_msg = err_msg + ": " + stderr_clean
            self.fence_stop_error = err_msg
            rc_after, state_after, err_after = self._safe_query_service_state(self.fence_service)
            self.fence_service_final_state = state_after
            if rc_after == 0 and state_after == "active":
                self.fence_service_stopped_by_deploy = False
            else:
                self.fence_service_stopped_by_deploy = True
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                err_msg,
                {
                    "fence_service": self.fence_service,
                    "fence_initial_state": self.fence_initial_state,
                    "returncode": stop_proc.returncode,
                    "stderr": stderr_clean,
                    "fence_stop_error": err_msg,
                    "fence_service_final_state": state_after,
                    "is_active_stderr": err_after,
                },
            )

        rc_after, state_after, err_after = self._safe_query_service_state(self.fence_service)
        self.fence_service_final_state = state_after
        if rc_after == 0 and state_after == "active":
            err_msg = "fence_service " + self.fence_service + " is STILL active after systemctl stop"
            self.fence_stop_error = err_msg
            self.fence_service_stopped_by_deploy = False
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                err_msg,
                {
                    "fence_service": self.fence_service,
                    "fence_initial_state": self.fence_initial_state,
                    "state": state_after,
                    "stderr": err_after,
                    "fence_stop_error": err_msg,
                    "fence_service_final_state": state_after,
                },
            )
        if state_after != "inactive" or rc_after == 0 or rc_after is None:
            err_msg = (
                "fence_service "
                + self.fence_service
                + " did not reach strictly inactive state after systemctl stop (state="
                + state_after
                + ", rc="
                + str(rc_after)
                + ")"
            )
            self.fence_stop_error = err_msg
            self.fence_service_stopped_by_deploy = True
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                err_msg,
                {
                    "fence_service": self.fence_service,
                    "fence_initial_state": self.fence_initial_state,
                    "state": state_after,
                    "returncode": rc_after,
                    "stderr": err_after,
                    "fence_stop_error": err_msg,
                    "fence_service_final_state": state_after,
                },
            )
        self.fence_service_stopped_by_deploy = True

        # Optional pre-fence race injection point (after service stop, before BEGIN IMMEDIATE)
        self._maybe_run_before_fence_acquire_hook()

        # Step 2: Re-verify canonical DB identity right before acquiring BEGIN IMMEDIATE
        try:
            current_identity = _file_canonical_identity(self.canonical_hubbot_db)
        except OSError as exc:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Failed to verify canonical identity before BEGIN IMMEDIATE: " + str(exc),
                {"canonical_hubbot_db": self.canonical_hubbot_db},
            )
        if current_identity != self.canonical_identity:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Canonical hubbot-rust.db identity changed before BEGIN IMMEDIATE",
                {
                    "expected_identity": _identity_to_dict(self.canonical_identity),
                    "actual_identity": _identity_to_dict(current_identity),
                },
            )

        # Step 3: Acquire DB-level write-claim fence via BEGIN IMMEDIATE (RESERVED / WAL write lock)
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = sqlite3.connect(
                self.canonical_hubbot_db,
                isolation_level=None,
                timeout=0.1,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as exc:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Failed to acquire SQLite BEGIN IMMEDIATE write-claim fence on "
                + self.canonical_hubbot_db
                + ": "
                + str(exc),
                {"canonical_hubbot_db": self.canonical_hubbot_db, "sqlite_error": str(exc)},
            )

        self.fence_conn = conn
        self.db_lock_released = False

        if not self.fence_conn.in_transaction:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "SQLite BEGIN IMMEDIATE did not enter active transaction state",
                {"canonical_hubbot_db": self.canonical_hubbot_db},
            )

        # Step 4: Post-fence idle verification & data_version capture INSIDE BEGIN IMMEDIATE
        try:
            active_canonical = _query_active_hubbot_jobs_on_conn(
                conn=self.fence_conn,
                db_label=self.canonical_hubbot_db,
                stage=STAGE_ADMISSION_FENCE,
                exit_code=EXIT_ADMISSION_FENCE,
                require_table=True,
            )
            other_active = _check_all_dbs_for_active_hubbot_jobs(
                plan=self.plan,
                stage=STAGE_ADMISSION_FENCE,
                exit_code=EXIT_ADMISSION_FENCE,
                skip_canonical_path=self.canonical_hubbot_db,
            )
            combined_active: List[Dict[str, Any]] = []
            if active_canonical:
                combined_active.extend(active_canonical)
            if other_active:
                combined_active.extend(other_active)

            dv_row = self.fence_conn.execute("PRAGMA data_version").fetchone()
            if dv_row is None:
                raise DeployStageError(
                    STAGE_ADMISSION_FENCE,
                    EXIT_ADMISSION_FENCE,
                    "PRAGMA data_version returned empty result on canonical hubbot DB",
                    {"canonical_hubbot_db": self.canonical_hubbot_db},
                )
            self.initial_data_version = int(dv_row[0])
        except DeployStageError:
            raise
        except sqlite3.Error as exc:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Failed post-fence verification inside BEGIN IMMEDIATE: " + str(exc),
                {"canonical_hubbot_db": self.canonical_hubbot_db},
            )

        if len(combined_active) > 0:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Post-fence check inside BEGIN IMMEDIATE caught active hubbot_jobs ("
                + str(len(combined_active))
                + "); aborting fail-closed",
                {
                    "canonical_hubbot_db": self.canonical_hubbot_db,
                    "in_flight_jobs": combined_active,
                    "initial_data_version": self.initial_data_version,
                },
            )

        self.fence_acquired = True
        self.assertions_passed.append("post_acquire")
        return self.summary()

    def assert_held(self, checkpoint: str) -> None:
        """Assert BOTH fence_service == 'inactive' AND BEGIN IMMEDIATE DB fence remain unbroken."""
        if self.fault_hook is not None:
            self.fault_hook(
                "before_fence_assert",
                {
                    "checkpoint": checkpoint,
                    "canonical_hubbot_db": self.canonical_hubbot_db,
                    "mode": self.mode,
                    "fence_service": self.fence_service,
                },
            )

        if not self.fence_acquired or self.fence_conn is None or self.db_lock_released:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Admission fence is not held at checkpoint '" + checkpoint + "'",
                {"checkpoint": checkpoint},
            )

        if not self.fence_conn.in_transaction:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "SQLite BEGIN IMMEDIATE transaction dropped before checkpoint '" + checkpoint + "'",
                {"checkpoint": checkpoint, "canonical_hubbot_db": self.canonical_hubbot_db},
            )

        # Verify canonical DB identity unchanged
        try:
            current_identity = _file_canonical_identity(self.canonical_hubbot_db)
        except OSError as exc:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Failed to verify canonical DB identity at checkpoint '" + checkpoint + "': " + str(exc),
                {"checkpoint": checkpoint, "canonical_hubbot_db": self.canonical_hubbot_db},
            )
        if current_identity != self.canonical_identity:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "Canonical hubbot-rust.db identity changed at checkpoint '" + checkpoint + "'",
                {
                    "checkpoint": checkpoint,
                    "expected_identity": _identity_to_dict(self.canonical_identity),
                    "actual_identity": _identity_to_dict(current_identity),
                },
            )

        # Verify PRAGMA data_version unchanged & active_jobs == 0
        try:
            dv_row = self.fence_conn.execute("PRAGMA data_version").fetchone()
            current_dv = int(dv_row[0]) if dv_row is not None else -1
            if current_dv != self.initial_data_version:
                raise DeployStageError(
                    STAGE_ADMISSION_FENCE,
                    EXIT_ADMISSION_FENCE,
                    "hubbot-rust.db PRAGMA data_version changed during fenced deploy at checkpoint '"
                    + checkpoint
                    + "'",
                    {
                        "checkpoint": checkpoint,
                        "initial_data_version": self.initial_data_version,
                        "current_data_version": current_dv,
                    },
                )
            active_canonical = _query_active_hubbot_jobs_on_conn(
                conn=self.fence_conn,
                db_label=self.canonical_hubbot_db,
                stage=STAGE_ADMISSION_FENCE,
                exit_code=EXIT_ADMISSION_FENCE,
                require_table=True,
            )
            other_active = _check_all_dbs_for_active_hubbot_jobs(
                plan=self.plan,
                stage=STAGE_ADMISSION_FENCE,
                exit_code=EXIT_ADMISSION_FENCE,
                skip_canonical_path=self.canonical_hubbot_db,
            )
            combined_active: List[Dict[str, Any]] = []
            if active_canonical:
                combined_active.extend(active_canonical)
            if other_active:
                combined_active.extend(other_active)
            if len(combined_active) > 0:
                raise DeployStageError(
                    STAGE_ADMISSION_FENCE,
                    EXIT_ADMISSION_FENCE,
                    "Active hubbot_jobs detected at fenced checkpoint '" + checkpoint + "'",
                    {"checkpoint": checkpoint, "in_flight_jobs": combined_active},
                )
        except DeployStageError:
            raise
        except sqlite3.Error as exc:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "SQLite fence check failed at checkpoint '" + checkpoint + "': " + str(exc),
                {"checkpoint": checkpoint, "canonical_hubbot_db": self.canonical_hubbot_db},
            )

        # Strictly require fence_service == "inactive" (never != "active")
        rc_act, raw_state, act_err = self._query_service_is_active(self.fence_service)
        act_state = raw_state if raw_state else "unknown"
        self.fence_service_final_state = act_state
        if act_state != "inactive" or rc_act == 0:
            raise DeployStageError(
                STAGE_ADMISSION_FENCE,
                EXIT_ADMISSION_FENCE,
                "fence_service "
                + self.fence_service
                + " is not strictly inactive at checkpoint '"
                + checkpoint
                + "' (state="
                + act_state
                + ", rc="
                + str(rc_act)
                + ")",
                {
                    "checkpoint": checkpoint,
                    "fence_service": self.fence_service,
                    "state": act_state,
                    "fence_service_final_state": act_state,
                    "returncode": rc_act,
                    "stderr": act_err,
                },
            )

        self.assertions_passed.append(checkpoint)

    def release_db_lock(self) -> None:
        """Idempotently ROLLBACK and close BEGIN IMMEDIATE connection (0 bytes written to live DB)."""
        if self.fence_conn is None:
            return
        conn = self.fence_conn
        self.fence_conn = None
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        try:
            conn.close()
        except sqlite3.Error:
            pass
        self.db_lock_released = True

    def resume_after_target_restart(self, target_service: str) -> None:
        """Resume fence_service & verify HTTP 200 readiness strictly after target restart & post_verify."""
        self.release_db_lock()

        if target_service == self.fence_service:
            return
        if self.fence_service_stopped_by_deploy and not self.fence_service_restarted_by_deploy:
            ok, err_msg, final_state = self._attempt_start_fence_service()
            if not ok:
                raise DeployStageError(
                    STAGE_FENCE_RECOVERY,
                    EXIT_FENCE_RECOVERY_FAILED,
                    err_msg or ("Failed to recover fence_service " + self.fence_service),
                    {
                        "fence_service": self.fence_service,
                        "fence_health_url": self.fence_health_url,
                        "fence_health_result": self.fence_health_result,
                        "fence_recovery_attempted": True,
                        "fence_recovery_ok": False,
                        "fence_readiness_ok": bool(self.fence_readiness_ok),
                        "fence_recovery_error": err_msg,
                        "fence_service_final_state": final_state,
                        "target_service_restarted": bool(self.state["restarts_invoked"] > 0),
                        "manual_action_required": True,
                    },
                )

    def cleanup_in_finally(self) -> None:
        """Always rollback DB fence and restore stopped fence_service (with readiness verification)."""
        self.release_db_lock()

        if (
            self.fence_service_stopped_by_deploy
            and not self.fence_service_restarted_by_deploy
            and not self.fence_recovery_attempted
        ):
            ok, err_msg, final_state = self._attempt_start_fence_service()
            action_entry: Dict[str, Any] = {
                "action": "systemctl_start_fence_service",
                "fence_service": self.fence_service,
                "ok": ok,
                "readiness_ok": self.fence_readiness_ok,
                "final_state": final_state,
            }
            if err_msg is not None:
                action_entry["error"] = err_msg
            self.cleanup_actions.append(action_entry)
        elif self.fence_service_final_state is None:
            _, final_state, _ = self._safe_query_service_state(self.fence_service)
            self.fence_service_final_state = final_state

    def summary(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "fence_service": self.fence_service,
            "fence_health_url": self.fence_health_url,
            "fence_health_result": self.fence_health_result,
            "canonical_hubbot_db": self.canonical_hubbot_db,
            "canonical_identity": _identity_to_dict(self.canonical_identity),
            "fence_acquired": self.fence_acquired,
            "dry_run_validated_only": self.dry_run_validated_only,
            "db_lock_released": self.db_lock_released,
            "initial_data_version": self.initial_data_version,
            "assertions_passed": list(self.assertions_passed),
            "fence_initial_state": self.fence_initial_state,
            "fence_service_was_active": self.fence_service_was_active,
            "fence_service_stopped_by_deploy": self.fence_service_stopped_by_deploy,
            "fence_service_restarted_by_deploy": self.fence_service_restarted_by_deploy,
            "fence_stop_error": self.fence_stop_error,
            "fence_recovery_attempted": self.fence_recovery_attempted,
            "fence_recovery_ok": self.fence_recovery_ok,
            "fence_readiness_ok": self.fence_readiness_ok,
            "fence_recovery_error": self.fence_recovery_error,
            "fence_service_final_state": self.fence_service_final_state,
            "manual_action_required": self.manual_action_required,
            "health_verified_under_fence": self.health_verified_under_fence,
            "cleanup_actions": list(self.cleanup_actions),
        }


def _maybe_inject_restore_open_fault(
    db_name: str,
    backup_db_path: Path,
    fault_hook: Optional[Callable[[str, Dict[str, Any]], None]],
) -> None:
    """Optional fault-injection hook strictly BEFORE restore-open verification."""
    if fault_hook is not None:
        fault_hook(
            "before_restore_open",
            {"db_name": db_name, "backup_path": str(backup_db_path)},
        )

    env_val = os.environ.get(FAULT_INJECT_ENV, "").strip()
    if not env_val:
        return
    if env_val == "corrupt_backup_before_restore_open" or env_val == (
        "corrupt_backup_before_restore_open:" + db_name
    ):
        with backup_db_path.open("r+b") as fh:
            fh.seek(0)
            fh.write(b"CORRUPTED_BY_FAULT_INJECTION____" * 8)
            fh.flush()
            os.fsync(fh.fileno())
        return

    drop_prefix = "drop_table_before_restore_open:" + db_name + ":"
    if env_val.startswith(drop_prefix):
        table_to_drop = env_val[len(drop_prefix):].strip()
        if SQL_IDENT_RE.match(table_to_drop):
            conn = sqlite3.connect(str(backup_db_path), timeout=5.0)
            try:
                conn.execute('DROP TABLE IF EXISTS "' + table_to_drop + '"')
                conn.commit()
            finally:
                conn.close()


def _verify_restore_open(
    db_name: str,
    backup_db_path: Path,
    required_tables: Sequence[str],
) -> Dict[str, Any]:
    """Re-open backed-up SQLite file in read-only URI mode and verify integrity + required tables."""
    ro_conn: Optional[sqlite3.Connection] = None
    table_counts: Dict[str, int] = {}
    try:
        ro_conn = _open_sqlite_readonly(backup_db_path)
        integrity_rows = ro_conn.execute("PRAGMA integrity_check").fetchall()
        integrity_vals = [str(r[0]) for r in integrity_rows]
        if integrity_vals != ["ok"]:
            raise DeployStageError(
                STAGE_RESTORE_OPEN,
                EXIT_RESTORE_OPEN,
                "Backup restore-open integrity_check failed for " + db_name,
                {
                    "db_name": db_name,
                    "backup_path": str(backup_db_path),
                    "integrity_check": integrity_vals,
                },
            )

        for table_name in required_tables:
            exists_row = ro_conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table_name,),
            ).fetchone()
            if exists_row is None:
                raise DeployStageError(
                    STAGE_RESTORE_OPEN,
                    EXIT_RESTORE_OPEN,
                    "Backup restore-open missing required table '" + table_name + "' in " + db_name,
                    {
                        "db_name": db_name,
                        "backup_path": str(backup_db_path),
                        "missing_table": table_name,
                    },
                )
            count_row = ro_conn.execute(
                'SELECT count(*) FROM "' + table_name + '"'
            ).fetchone()
            table_counts[table_name] = int(count_row[0]) if count_row is not None else 0
    except DeployStageError:
        raise
    except (sqlite3.Error, OSError) as exc:
        raise DeployStageError(
            STAGE_RESTORE_OPEN,
            EXIT_RESTORE_OPEN,
            "Backup restore-open failed for " + db_name + ": " + str(exc),
            {"db_name": db_name, "backup_path": str(backup_db_path)},
        )
    finally:
        if ro_conn is not None:
            try:
                ro_conn.close()
            except sqlite3.Error:
                pass

    try:
        backup_sha, backup_size = _sha256_file(backup_db_path)
    except OSError as exc:
        raise DeployStageError(
            STAGE_RESTORE_OPEN,
            EXIT_RESTORE_OPEN,
            "Failed to hash verified backup DB " + db_name + ": " + str(exc),
            {"db_name": db_name, "backup_path": str(backup_db_path)},
        )

    return {
        "sha256": backup_sha,
        "size_bytes": backup_size,
        "integrity_check": "ok",
        "restore_open_ok": True,
        "required_tables_counts": table_counts,
    }


def stage_backup_and_verify(
    plan: Dict[str, Any],
    backup_root: Path,
    state: Dict[str, Any],
    fault_hook: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> Dict[str, Any]:
    """Stage 3: Create mode-0700 backup dir, backup & restore-open DBs, backup files, write manifest."""
    try:
        os.makedirs(str(backup_root), exist_ok=True)
    except OSError as exc:
        raise DeployStageError(
            STAGE_BACKUP_AND_VERIFY,
            EXIT_BACKUP_AND_VERIFY,
            "Failed to prepare backup_root " + str(backup_root) + ": " + str(exc),
            {"backup_root": str(backup_root)},
        )

    dir_name = "a1-deploy-" + _utc_stamp() + "-" + str(os.getpid()) + "-" + secrets.token_hex(2)
    backup_dir = backup_root / dir_name
    try:
        os.mkdir(str(backup_dir), 0o700)
        os.chmod(str(backup_dir), 0o700)
        files_backup_dir = backup_dir / "files"
        os.mkdir(str(files_backup_dir), 0o700)
        os.chmod(str(files_backup_dir), 0o700)
        code_pre_deploy_dir = backup_dir / "code-pre-deploy"
        os.mkdir(str(code_pre_deploy_dir), 0o700)
        os.chmod(str(code_pre_deploy_dir), 0o700)
    except OSError as exc:
        raise DeployStageError(
            STAGE_BACKUP_AND_VERIFY,
            EXIT_BACKUP_AND_VERIFY,
            "Failed to create backup directory under " + str(backup_root) + ": " + str(exc),
            {"backup_root": str(backup_root), "backup_dir": str(backup_dir)},
        )

    state["backup_dir"] = str(backup_dir.resolve())

    # Optional test hook for deterministic Stage 3 signal/concurrency testing
    if fault_hook is not None:
        fault_hook("in_stage3_backup", {"backup_dir": state["backup_dir"]})
    stage3_env_val = os.environ.get(FAULT_INJECT_ENV, "").strip()
    if stage3_env_val.startswith("pause_in_stage3_until_signal:"):
        ready_path_str = stage3_env_val[len("pause_in_stage3_until_signal:"):].strip()
        if ready_path_str:
            ready_tmp = ready_path_str + ".tmp." + str(os.getpid())
            with open(ready_tmp, "w", encoding="utf-8") as rfh:
                rfh.write(
                    json.dumps(
                        {
                            "pid": os.getpid(),
                            "stage": STAGE_BACKUP_AND_VERIFY,
                            "backup_dir": state["backup_dir"],
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )
                rfh.flush()
                os.fsync(rfh.fileno())
            os.replace(ready_tmp, ready_path_str)
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                time.sleep(0.05)

    # 1. Backup every SQLite database via online backup API + integrity_check + read-only restore-open
    backed_up_dbs: List[Dict[str, Any]] = []
    for db_spec in plan["databases"]:
        db_name = db_spec["name"]
        src_db_path = Path(db_spec["path"])
        dst_db_path = backup_dir / db_name

        try:
            src_size = src_db_path.stat().st_size
        except OSError as exc:
            raise DeployStageError(
                STAGE_BACKUP_AND_VERIFY,
                EXIT_BACKUP_AND_VERIFY,
                "Cannot stat source DB " + db_name + ": " + str(exc),
                {"db_name": db_name, "source_path": str(src_db_path)},
            )
        if src_size == 0:
            raise DeployStageError(
                STAGE_BACKUP_AND_VERIFY,
                EXIT_BACKUP_AND_VERIFY,
                "Source DB file is empty (0 bytes): " + db_name,
                {"db_name": db_name, "source_path": str(src_db_path)},
            )

        src_conn: Optional[sqlite3.Connection] = None
        dst_conn: Optional[sqlite3.Connection] = None
        try:
            src_conn = sqlite3.connect(str(src_db_path), timeout=10.0)
            src_conn.execute("PRAGMA query_only = ON")
            dst_conn = sqlite3.connect(str(dst_db_path), timeout=10.0)
            src_conn.backup(dst_conn, pages=64)
            # Convert backup copy to rollback journal mode (DELETE) so ?mode=ro restore-open
            # ALWAYS succeeds even when live source DB is in WAL mode.
            dst_conn.execute("PRAGMA journal_mode=DELETE")
            integrity_rows = dst_conn.execute("PRAGMA integrity_check").fetchall()
            integrity_vals = [str(r[0]) for r in integrity_rows]
            if integrity_vals != ["ok"]:
                raise DeployStageError(
                    STAGE_BACKUP_AND_VERIFY,
                    EXIT_BACKUP_AND_VERIFY,
                    "SQLite backup PRAGMA integrity_check failed for " + db_name,
                    {
                        "db_name": db_name,
                        "source_path": str(src_db_path),
                        "backup_path": str(dst_db_path),
                        "integrity_check": integrity_vals,
                    },
                )
        except DeployStageError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise DeployStageError(
                STAGE_BACKUP_AND_VERIFY,
                EXIT_BACKUP_AND_VERIFY,
                "SQLite backup failed for " + db_name + ": " + str(exc),
                {
                    "db_name": db_name,
                    "source_path": str(src_db_path),
                    "backup_path": str(dst_db_path),
                },
            )
        finally:
            if dst_conn is not None:
                try:
                    dst_conn.close()
                except sqlite3.Error:
                    pass
            if src_conn is not None:
                try:
                    src_conn.close()
                except sqlite3.Error:
                    pass

        try:
            os.chmod(str(dst_db_path), 0o600)
        except OSError:
            pass

        # Optional test fault injection strictly before restore-open verification
        _maybe_inject_restore_open_fault(db_name, dst_db_path, fault_hook)

        # Mandatory read-only URI restore-open verification
        restore_meta = _verify_restore_open(
            db_name=db_name,
            backup_db_path=dst_db_path,
            required_tables=db_spec["required_tables"],
        )

        backed_up_dbs.append(
            {
                "name": db_name,
                "source_path": str(src_db_path),
                "backup_path": str(dst_db_path.resolve()),
                "sha256": restore_meta["sha256"],
                "size_bytes": restore_meta["size_bytes"],
                "integrity_check": restore_meta["integrity_check"],
                "restore_open_ok": restore_meta["restore_open_ok"],
                "required_tables_counts": restore_meta["required_tables_counts"],
            }
        )

    # 2. Backup every existing dest file + every backup_extra_files entry, verify SHA-256 match
    backup_targets: Dict[str, str] = {}
    for f_spec in plan["files"]:
        dest_p = Path(f_spec["dest"])
        if dest_p.is_file():
            resolved_key = str(dest_p.resolve())
            backup_targets[resolved_key] = "dest"

    for extra_str in plan["backup_extra_files"]:
        resolved_key = str(Path(extra_str).resolve())
        if resolved_key in backup_targets:
            backup_targets[resolved_key] = "dest+extra"
        else:
            backup_targets[resolved_key] = "extra"

    backed_up_files: List[Dict[str, Any]] = []
    for idx, (orig_path_str, kind) in enumerate(sorted(backup_targets.items())):
        orig_path = Path(orig_path_str)
        safe_name = str(idx).zfill(3) + "_" + orig_path.name
        dst_file_path = files_backup_dir / safe_name
        try:
            orig_sha, orig_size = _sha256_file(orig_path)
            shutil.copy2(str(orig_path), str(dst_file_path))
            with dst_file_path.open("rb") as fh:
                os.fsync(fh.fileno())
            copy_sha, copy_size = _sha256_file(dst_file_path)
        except OSError as exc:
            raise DeployStageError(
                STAGE_BACKUP_AND_VERIFY,
                EXIT_BACKUP_AND_VERIFY,
                "Failed to back up file " + orig_path_str + ": " + str(exc),
                {"source_path": orig_path_str, "backup_path": str(dst_file_path)},
            )

        if copy_sha != orig_sha or copy_size != orig_size:
            raise DeployStageError(
                STAGE_BACKUP_AND_VERIFY,
                EXIT_BACKUP_AND_VERIFY,
                "Backup file SHA-256 verification mismatch for " + orig_path_str,
                {
                    "source_path": orig_path_str,
                    "backup_path": str(dst_file_path),
                    "expected_sha256": orig_sha,
                    "actual_sha256": copy_sha,
                },
            )

        backed_up_files.append(
            {
                "source_path": orig_path_str,
                "backup_path": str(dst_file_path.resolve()),
                "sha256": copy_sha,
                "size_bytes": copy_size,
                "kind": kind,
            }
        )

    # 3. Write backup-manifest.json atomically (tmp + fsync + os.replace) and re-read to verify
    backup_manifest = {
        "schema_version": 1,
        "profile": plan["profile"],
        "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
        "created_at_utc": _utc_now_iso(),
        "service": plan["exec_check"]["service"],
        "deploy_manifest_path": plan["manifest_path"],
        "backup_dir": str(backup_dir.resolve()),
        "code_pre_deploy_dir": str(code_pre_deploy_dir.resolve()),
        "required_db_names": list(plan["required_db_names"]),
        "databases": backed_up_dbs,
        "files": backed_up_files,
    }
    manifest_final = backup_dir / "backup-manifest.json"
    manifest_tmp = backup_dir / ("backup-manifest.json.tmp." + str(os.getpid()))
    serialized = json.dumps(backup_manifest, indent=2, sort_keys=True) + "\n"
    try:
        with manifest_tmp.open("w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(str(manifest_tmp), 0o600)
        os.replace(str(manifest_tmp), str(manifest_final))
        _fsync_directory(backup_dir)

        reread_text = manifest_final.read_text(encoding="utf-8")
        reread_obj = json.loads(reread_text)
    except (OSError, ValueError) as exc:
        if manifest_tmp.exists():
            try:
                manifest_tmp.unlink()
            except OSError:
                pass
        raise DeployStageError(
            STAGE_BACKUP_AND_VERIFY,
            EXIT_BACKUP_AND_VERIFY,
            "Failed to write or re-read backup-manifest.json: " + str(exc),
            {"backup_manifest_path": str(manifest_final)},
        )
    except BaseException:
        if manifest_tmp.exists():
            try:
                manifest_tmp.unlink()
            except OSError:
                pass
        raise

    if (
        not isinstance(reread_obj, dict)
        or reread_obj.get("schema_version") != 1
        or reread_obj.get("db_auto_restore_forbidden") is not True
        or len(reread_obj.get("databases", [])) != len(backed_up_dbs)
        or len(reread_obj.get("files", [])) != len(backed_up_files)
    ):
        raise DeployStageError(
            STAGE_BACKUP_AND_VERIFY,
            EXIT_BACKUP_AND_VERIFY,
            "Re-read backup-manifest.json failed consistency verification",
            {"backup_manifest_path": str(manifest_final)},
        )

    state["backup_manifest_path"] = str(manifest_final.resolve())
    return backup_manifest


def _maybe_inject_apply_replace_fault(
    idx: int,
    dest_path: Path,
    fault_hook: Optional[Callable[[str, Dict[str, Any]], None]],
) -> None:
    """Optional fault-injection hook strictly BEFORE os.replace for file `idx`."""
    if fault_hook is not None:
        fault_hook(
            "before_replace",
            {"index": idx, "dest": str(dest_path)},
        )

    env_val = os.environ.get(FAULT_INJECT_ENV, "").strip()
    if not env_val:
        return
    if env_val == ("fail_apply_replace_index:" + str(idx)):
        raise OSError("Injected mid-swap os.replace failure at index " + str(idx) + " (" + str(dest_path) + ")")
    if env_val == ("fail_apply_replace_dest:" + dest_path.name):
        raise OSError("Injected mid-swap os.replace failure for " + str(dest_path))
    if idx == 1 and env_val.startswith("pause_in_stage4_mid_swap_until_signal:"):
        ready_path_str = env_val[len("pause_in_stage4_mid_swap_until_signal:"):].strip()
        if ready_path_str:
            ready_tmp = ready_path_str + ".tmp." + str(os.getpid())
            with open(ready_tmp, "w", encoding="utf-8") as rfh:
                rfh.write(
                    json.dumps(
                        {
                            "pid": os.getpid(),
                            "stage": STAGE_APPLY_FILES,
                            "before_index": idx,
                            "dest": str(dest_path),
                        },
                        sort_keys=True,
                    )
                    + "\n"
                )
                rfh.flush()
                os.fsync(rfh.fileno())
            os.replace(ready_tmp, ready_path_str)
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                time.sleep(0.05)


def _rollback_replaced_code_files(
    replaced_indices: Sequence[int],
    snapshots: Sequence[Dict[str, Any]],
    forbidden_db_paths: Set[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Restore ONLY already-replaced code files from code-pre-deploy/ via atomic temp+os.replace.

    NEVER touches or auto-restores any production SQLite database file.
    """
    assert DB_AUTO_RESTORE_FORBIDDEN is True
    rolled_back: List[Dict[str, Any]] = []
    rollback_errors: List[Dict[str, Any]] = []

    for r_idx in reversed(list(replaced_indices)):
        snap = snapshots[r_idx]
        dest_str = snap["dest"]
        dest_path = Path(dest_str)
        resolved_dest = _canonical_path(dest_str)

        # Hard defense-in-depth: NEVER touch any database file during rollback
        if resolved_dest in forbidden_db_paths:
            rollback_errors.append(
                {
                    "index": r_idx,
                    "dest": dest_str,
                    "error": "Refused rollback on forbidden database path",
                }
            )
            continue

        if snap["existed"]:
            backup_copy = Path(snap["backup_path"])
            orig_mode = int(snap["original_mode"])
            orig_sha = str(snap["original_sha256"])
            tmp_restore: Optional[str] = None
            try:
                fd, tmp_restore = tempfile.mkstemp(
                    prefix=".a1rollback.",
                    suffix=".tmp",
                    dir=str(dest_path.parent),
                )
                with os.fdopen(fd, "wb") as out_fh:
                    with backup_copy.open("rb") as in_fh:
                        shutil.copyfileobj(in_fh, out_fh, length=65536)
                    out_fh.flush()
                    os.fsync(out_fh.fileno())
                os.chmod(tmp_restore, orig_mode)
                os.replace(tmp_restore, str(dest_path))
                tmp_restore = None
                _fsync_directory(dest_path.parent)

                restored_sha, _ = _sha256_file(dest_path)
                if restored_sha != orig_sha:
                    raise OSError(
                        "Restored file SHA-256 mismatch for "
                        + dest_str
                        + " (expected "
                        + orig_sha
                        + ", got "
                        + restored_sha
                        + ")"
                    )
                rolled_back.append(
                    {
                        "index": r_idx,
                        "dest": dest_str,
                        "action": "restored_from_code_pre_deploy",
                        "backup_path": str(backup_copy),
                        "restored_sha256": restored_sha,
                        "restored_mode": oct(orig_mode),
                    }
                )
            except OSError as exc:
                if tmp_restore is not None:
                    try:
                        os.unlink(tmp_restore)
                    except OSError:
                        pass
                rollback_errors.append(
                    {
                        "index": r_idx,
                        "dest": dest_str,
                        "error": str(exc),
                    }
                )
        else:
            try:
                if dest_path.exists():
                    dest_path.unlink()
                    _fsync_directory(dest_path.parent)
                rolled_back.append(
                    {
                        "index": r_idx,
                        "dest": dest_str,
                        "action": "removed_newly_created_file",
                    }
                )
            except OSError as exc:
                rollback_errors.append(
                    {
                        "index": r_idx,
                        "dest": dest_str,
                        "error": str(exc),
                    }
                )

    return rolled_back, rollback_errors


def stage_apply_files(
    plan: Dict[str, Any],
    state: Dict[str, Any],
    fault_hook: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    fence: Optional[_AdmissionFence] = None,
) -> List[Dict[str, Any]]:
    """Stage 4: Snapshot pre-deploy code, stage & fsync ALL temp files, then atomically replace with rollback."""
    backup_dir_str = state.get("backup_dir")
    if not backup_dir_str or not Path(backup_dir_str).is_dir():
        raise DeployStageError(
            STAGE_APPLY_FILES,
            EXIT_APPLY_FILES,
            "Cannot apply files without verified backup_dir from Stage 3",
            {"backup_dir": backup_dir_str},
        )

    code_pre_deploy_dir = Path(backup_dir_str) / "code-pre-deploy"
    try:
        os.makedirs(str(code_pre_deploy_dir), mode=0o700, exist_ok=True)
        os.chmod(str(code_pre_deploy_dir), 0o700)
    except OSError as exc:
        raise DeployStageError(
            STAGE_APPLY_FILES,
            EXIT_APPLY_FILES,
            "Failed to prepare code-pre-deploy directory: " + str(exc),
            {"code_pre_deploy_dir": str(code_pre_deploy_dir)},
        )

    forbidden_db_paths: Set[str] = set(plan.get("forbidden_db_paths", []))
    for db_spec in plan["databases"]:
        forbidden_db_paths.add(_canonical_path(db_spec["path"]))

    # Phase 4A: Copy exact pre-deploy bytes + mode of every existing dest into code-pre-deploy/
    snapshots: List[Dict[str, Any]] = []
    for idx, f_spec in enumerate(plan["files"]):
        dest_path = Path(f_spec["dest"])
        if _canonical_path(str(dest_path)) in forbidden_db_paths:
            raise DeployStageError(
                STAGE_APPLY_FILES,
                EXIT_APPLY_FILES,
                "Refused to overwrite production database file: " + str(dest_path),
                {"dest": str(dest_path), "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN},
            )
        if dest_path.is_file():
            snap_name = str(idx).zfill(3) + "_" + dest_path.name
            snap_path = code_pre_deploy_dir / snap_name
            try:
                orig_mode = stat.S_IMODE(dest_path.stat().st_mode)
                orig_sha, orig_size = _sha256_file(dest_path)
                shutil.copy2(str(dest_path), str(snap_path))
                os.chmod(str(snap_path), orig_mode)
                with snap_path.open("rb") as fh:
                    os.fsync(fh.fileno())
                copy_sha, copy_size = _sha256_file(snap_path)
                if copy_sha != orig_sha or copy_size != orig_size:
                    raise OSError("Pre-deploy code snapshot SHA-256 mismatch for " + str(dest_path))
            except OSError as exc:
                raise DeployStageError(
                    STAGE_APPLY_FILES,
                    EXIT_APPLY_FILES,
                    "Failed to snapshot pre-deploy code file " + str(dest_path) + ": " + str(exc),
                    {"dest": str(dest_path), "snapshot_path": str(snap_path)},
                )
            snapshots.append(
                {
                    "dest": str(dest_path),
                    "existed": True,
                    "backup_path": str(snap_path.resolve()),
                    "original_sha256": orig_sha,
                    "original_mode": orig_mode,
                }
            )
        else:
            snapshots.append(
                {
                    "dest": str(dest_path),
                    "existed": False,
                    "backup_path": None,
                    "original_sha256": None,
                    "original_mode": None,
                }
            )
    _fsync_directory(code_pre_deploy_dir)

    # Phase 4B: Stage ALL target files to temp files in destination directories + fsync BEFORE any os.replace
    staged_items: List[Dict[str, Any]] = []
    try:
        for idx, f_spec in enumerate(plan["files"]):
            src_path = Path(f_spec["src"])
            dest_path = Path(f_spec["dest"])
            expected_sha = f_spec["expected_sha256"]
            target_mode = f_spec["mode"]

            # Re-verify source SHA immediately before staging (TOCTOU guard)
            try:
                src_sha, _ = _sha256_file(src_path)
            except OSError as exc:
                raise DeployStageError(
                    STAGE_APPLY_FILES,
                    EXIT_APPLY_FILES,
                    "Failed to read source file before staging: " + str(src_path) + ": " + str(exc),
                    {"src": str(src_path), "dest": str(dest_path)},
                )
            if src_sha != expected_sha:
                raise DeployStageError(
                    STAGE_APPLY_FILES,
                    EXIT_APPLY_FILES,
                    "Source file changed before staging (SHA-256 mismatch): " + str(src_path),
                    {
                        "src": str(src_path),
                        "dest": str(dest_path),
                        "expected_sha256": expected_sha,
                        "actual_sha256": src_sha,
                    },
                )

            if target_mode is None:
                if snapshots[idx]["existed"] and snapshots[idx]["original_mode"] is not None:
                    target_mode = int(snapshots[idx]["original_mode"])
                else:
                    target_mode = 0o644

            tmp_path: Optional[str] = None
            try:
                fd, tmp_path = tempfile.mkstemp(
                    prefix=".a1deploy.",
                    suffix=".tmp",
                    dir=str(dest_path.parent),
                )
                with os.fdopen(fd, "wb") as out_fh:
                    with src_path.open("rb") as in_fh:
                        shutil.copyfileobj(in_fh, out_fh, length=65536)
                    out_fh.flush()
                    os.fsync(out_fh.fileno())
                os.chmod(tmp_path, target_mode)
                staged_sha, staged_size = _sha256_file(Path(tmp_path))
                if staged_sha != expected_sha:
                    raise OSError("Staged temp file SHA-256 mismatch for " + str(dest_path))
            except OSError as exc:
                if tmp_path is not None:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
                raise DeployStageError(
                    STAGE_APPLY_FILES,
                    EXIT_APPLY_FILES,
                    "Failed to stage temp file for " + str(dest_path) + ": " + str(exc),
                    {"src": str(src_path), "dest": str(dest_path)},
                )

            staged_items.append(
                {
                    "index": idx,
                    "src_path": src_path,
                    "dest_path": dest_path,
                    "tmp_path": tmp_path,
                    "expected_sha256": expected_sha,
                    "staged_size": staged_size,
                    "target_mode": target_mode,
                }
            )
    except BaseException:
        # Clean up ALL staged temp files before aborting (0 destinations touched)
        for item in staged_items:
            t_path = item.get("tmp_path")
            if t_path is not None:
                try:
                    os.unlink(t_path)
                except OSError:
                    pass
        raise

    # Phase 4C: Assert admission fence STILL held immediately before ANY os.replace swap
    if fence is not None:
        try:
            fence.assert_held("before_file_swap")
        except BaseException:
            for item in staged_items:
                t_path = item.get("tmp_path")
                if t_path is not None:
                    try:
                        os.unlink(t_path)
                    except OSError:
                        pass
            raise

    # Atomic replacement loop; on ANY mid-swap error or signal, immediately roll back ONLY replaced code files
    replaced_indices: List[int] = []
    applied: List[Dict[str, Any]] = []
    failed_item: Optional[Dict[str, Any]] = None

    try:
        for item in staged_items:
            failed_item = item
            idx = int(item["index"])
            dest_path = item["dest_path"]
            expected_sha = str(item["expected_sha256"])

            _maybe_inject_apply_replace_fault(idx, dest_path, fault_hook)

            os.replace(str(item["tmp_path"]), str(dest_path))
            item["tmp_path"] = None
            _fsync_directory(dest_path.parent)
            replaced_indices.append(idx)
            state["files_replaced"] = int(state["files_replaced"]) + 1

            installed_sha, installed_size = _sha256_file(dest_path)
            if installed_sha != expected_sha:
                raise OSError(
                    "Installed file SHA-256 verification failed for "
                    + str(dest_path)
                    + " (expected "
                    + expected_sha
                    + ", got "
                    + installed_sha
                    + ")"
                )

            applied.append(
                {
                    "src": str(item["src_path"]),
                    "dest": str(dest_path),
                    "sha256": installed_sha,
                    "size_bytes": installed_size,
                    "mode": oct(int(item["target_mode"])),
                    "pre_deploy_backup_path": snapshots[idx]["backup_path"],
                }
            )
    except DeployInterruptedError as sig_exc:
        # Clean up any un-swapped staged temp files and roll back partially swapped code files ONLY
        for item in staged_items:
            t_path = item.get("tmp_path")
            if t_path is not None:
                try:
                    os.unlink(t_path)
                except OSError:
                    pass
        if replaced_indices:
            rolled_back_files, rollback_errors = _rollback_replaced_code_files(
                replaced_indices=replaced_indices,
                snapshots=snapshots,
                forbidden_db_paths=forbidden_db_paths,
            )
            state["files_rolled_back"] = len(rolled_back_files)
            sig_exc.rollback_details = {
                "rolled_back_files": rolled_back_files,
                "rollback_errors": rollback_errors,
                "rollback_succeeded": len(rollback_errors) == 0,
                "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
                "databases_touched": [],
            }
        raise
    except OSError as swap_exc:
        # Clean up any un-swapped staged temp files
        for item in staged_items:
            t_path = item.get("tmp_path")
            if t_path is not None:
                try:
                    os.unlink(t_path)
                except OSError:
                    pass

        rolled_back_files, rollback_errors = _rollback_replaced_code_files(
            replaced_indices=replaced_indices,
            snapshots=snapshots,
            forbidden_db_paths=forbidden_db_paths,
        )
        state["files_rolled_back"] = len(rolled_back_files)

        failed_idx = int(failed_item["index"]) if failed_item is not None else -1
        failed_dest = str(failed_item["dest_path"]) if failed_item is not None else ""
        failed_src = str(failed_item["src_path"]) if failed_item is not None else ""

        raise DeployStageError(
            STAGE_APPLY_FILES,
            EXIT_APPLY_FILES,
            "Mid-swap file replacement failed at index "
            + str(failed_idx)
            + " ("
            + failed_dest
            + "): "
            + str(swap_exc)
            + "; rolled back "
            + str(len(rolled_back_files))
            + " code file(s) without restarting service or touching databases",
            {
                "failed_index": failed_idx,
                "failed_dest": failed_dest,
                "failed_src": failed_src,
                "error": str(swap_exc),
                "rolled_back_files": rolled_back_files,
                "rollback_errors": rollback_errors,
                "rollback_succeeded": len(rollback_errors) == 0,
                "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
                "databases_touched": [],
            },
        )

    state["apply_rollback_ctx"] = {
        "replaced_indices": list(replaced_indices),
        "snapshots": snapshots,
        "forbidden_db_paths": set(forbidden_db_paths),
    }
    return applied


def stage_restart_service(
    plan: Dict[str, Any],
    systemctl_bin: str,
    state: Dict[str, Any],
    fence: Optional[_AdmissionFence] = None,
) -> Dict[str, Any]:
    """Stage 5: Restart target systemd service while preserving admission fence invariants."""
    service = plan["exec_check"]["service"]

    # Re-assert admission fence immediately before restart; on breach, roll back code files & NEVER restart!
    if fence is not None:
        try:
            fence.assert_held("before_restart")
        except DeployStageError as fence_exc:
            rollback_ctx = state.get("apply_rollback_ctx")
            if isinstance(rollback_ctx, dict):
                rolled_back_files, rollback_errors = _rollback_replaced_code_files(
                    replaced_indices=rollback_ctx["replaced_indices"],
                    snapshots=rollback_ctx["snapshots"],
                    forbidden_db_paths=rollback_ctx["forbidden_db_paths"],
                )
                state["files_rolled_back"] = len(rolled_back_files)
                fence_exc.details["code_rolled_back_before_restart"] = True
                fence_exc.details["rolled_back_files"] = rolled_back_files
                fence_exc.details["rollback_errors"] = rollback_errors
                fence_exc.details["rollback_succeeded"] = len(rollback_errors) == 0
                fence_exc.details["db_auto_restore_forbidden"] = DB_AUTO_RESTORE_FORBIDDEN
            raise

    same_as_fence_service = (
        fence is not None
        and fence.mode == "quiesce_service"
        and fence.fence_service == service
    )

    if same_as_fence_service and fence is not None:
        # Target IS the fence service (currently stopped): release BEGIN IMMEDIATE lock
        # immediately before starting the new binary so startup hits zero lock contention.
        fence.release_db_lock()
        action = "start" if fence.fence_service_stopped_by_deploy else "restart"
        state["restarts_invoked"] = int(state["restarts_invoked"]) + 1
        fence.fence_recovery_attempted = True
        try:
            proc = _run_systemctl(systemctl_bin, [action, service], timeout=60.0)
        except (OSError, subprocess.SubprocessError) as exc:
            _, final_state, _ = fence._safe_query_service_state(service)
            fence.fence_service_final_state = final_state
            fence.fence_recovery_ok = False
            fence.fence_readiness_ok = False
            fence.fence_recovery_error = "Failed to invoke systemctl " + action + " for " + service + ": " + str(exc)
            fence.manual_action_required = True
            raise DeployStageError(
                STAGE_RESTART_SERVICE,
                EXIT_RESTART_SERVICE,
                fence.fence_recovery_error,
                {
                    "service": service,
                    "action": action,
                    "systemctl_bin": systemctl_bin,
                    "fence_service_final_state": final_state,
                    "fence_readiness_ok": False,
                    "manual_action_required": True,
                },
            )
        if proc.returncode != 0:
            _, final_state, _ = fence._safe_query_service_state(service)
            fence.fence_service_final_state = final_state
            fence.fence_recovery_ok = False
            fence.fence_readiness_ok = False
            fence.fence_recovery_error = (
                "systemctl " + action + " failed for " + service + " (rc=" + str(proc.returncode) + ")"
            )
            fence.manual_action_required = True
            raise DeployStageError(
                STAGE_RESTART_SERVICE,
                EXIT_RESTART_SERVICE,
                fence.fence_recovery_error,
                {
                    "service": service,
                    "action": action,
                    "returncode": proc.returncode,
                    "stdout": proc.stdout.strip(),
                    "stderr": proc.stderr.strip(),
                    "fence_service_final_state": final_state,
                    "fence_readiness_ok": False,
                    "manual_action_required": True,
                },
            )
        rc_act, final_state, _ = fence._safe_query_service_state(service)
        fence.fence_service_final_state = final_state
        if rc_act == 0 and final_state == "active":
            fence.fence_service_restarted_by_deploy = True
            fence.fence_recovery_ok = True
            fence.fence_recovery_error = None
            fence.manual_action_required = False
        else:
            fence.fence_recovery_ok = False
            fence.fence_readiness_ok = False
            fence.fence_recovery_error = (
                "Service " + service + " is not strictly active after systemctl " + action + " (state=" + final_state + ")"
            )
            fence.manual_action_required = True
            raise DeployStageError(
                STAGE_RESTART_SERVICE,
                EXIT_RESTART_SERVICE,
                fence.fence_recovery_error,
                {
                    "service": service,
                    "action": action,
                    "fence_service_final_state": final_state,
                    "fence_readiness_ok": False,
                    "manual_action_required": True,
                },
            )
        return {
            "service": service,
            "action": action,
            "returncode": proc.returncode,
            "same_as_fence_service": True,
        }

    # Target service != fence_service: restart target WHILE BEGIN IMMEDIATE is STILL held.
    # Fence release + fence_service start + fence_health_url readiness happen strictly AFTER Stage 6
    # post_verify (/health 200 OK) confirms the restarted target service is healthy without deadlocking!
    state["restarts_invoked"] = int(state["restarts_invoked"]) + 1
    try:
        proc = _run_systemctl(systemctl_bin, ["restart", service], timeout=60.0)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_RESTART_SERVICE,
            EXIT_RESTART_SERVICE,
            "Failed to invoke systemctl restart for " + service + ": " + str(exc),
            {"service": service, "systemctl_bin": systemctl_bin},
        )

    if proc.returncode != 0:
        raise DeployStageError(
            STAGE_RESTART_SERVICE,
            EXIT_RESTART_SERVICE,
            "systemctl restart failed for " + service + " (rc=" + str(proc.returncode) + ")",
            {
                "service": service,
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            },
        )

    return {
        "service": service,
        "action": "restart",
        "returncode": proc.returncode,
        "same_as_fence_service": False,
    }


def _check_health_url(
    health_url: str,
    timeout: float,
    retries: int,
    retry_delay: float,
) -> Dict[str, Any]:
    attempts = max(1, retries)
    last_error = ""
    last_status: Optional[int] = None
    for attempt in range(1, attempts + 1):
        try:
            req = urllib.request.Request(health_url, method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status_code = int(resp.getcode())
                last_status = status_code
                if status_code == 200:
                    return {
                        "url": health_url,
                        "status": status_code,
                        "attempts": attempt,
                    }
                last_error = "Non-200 HTTP status: " + str(status_code)
        except urllib.error.HTTPError as exc:
            last_status = int(exc.code)
            last_error = "HTTP error " + str(exc.code) + ": " + str(exc.reason)
        except (urllib.error.URLError, OSError) as exc:
            last_error = str(exc)

        if attempt < attempts:
            time.sleep(max(0.0, retry_delay))

    raise DeployStageError(
        STAGE_POST_VERIFY,
        EXIT_POST_VERIFY,
        "Health check failed for " + health_url + ": " + last_error,
        {
            "url": health_url,
            "last_status": last_status,
            "attempts": attempts,
            "error": last_error,
        },
    )


def stage_post_verify(
    plan: Dict[str, Any],
    systemctl_bin: str,
    proc_root: Path,
    health_timeout: float,
    health_retries: int,
    health_retry_delay: float,
) -> Dict[str, Any]:
    """Stage 6: Verify service active, /proc/<PID> actual executed SHA-256, health URL, and DB quick_check."""
    exec_check = plan["exec_check"]
    service = exec_check["service"]
    expected_exec_path = os.path.realpath(exec_check["expected_executed_path"])
    expected_exec_sha = exec_check["expected_sha256"]

    # 1. Verify service is active
    try:
        active_proc = _run_systemctl(systemctl_bin, ["is-active", service], timeout=30.0)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Failed to run systemctl is-active for " + service + ": " + str(exc),
            {"service": service},
        )
    active_state = active_proc.stdout.strip()
    if active_proc.returncode != 0 or active_state != "active":
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Service is not active after restart: " + service + " (" + active_state + ")",
            {
                "service": service,
                "returncode": active_proc.returncode,
                "state": active_state,
                "stderr": active_proc.stderr.strip(),
            },
        )

    # 2. Resolve ExecStart & MainPID via systemctl show
    try:
        show_proc = _run_systemctl(
            systemctl_bin,
            ["show", "-p", "ExecStart,MainPID", service],
            timeout=30.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Failed to run systemctl show for " + service + ": " + str(exc),
            {"service": service},
        )
    if show_proc.returncode != 0:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "systemctl show failed for " + service + " (rc=" + str(show_proc.returncode) + ")",
            {"service": service, "stderr": show_proc.stderr.strip()},
        )

    props: Dict[str, str] = {}
    for line in show_proc.stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()

    raw_pid = props.get("MainPID", "")
    exec_start_prop = props.get("ExecStart", "")
    if not raw_pid.isdigit() or int(raw_pid) <= 0:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Invalid or zero MainPID from systemctl show for " + service + ": " + raw_pid,
            {"service": service, "MainPID": raw_pid, "ExecStart": exec_start_prop},
        )
    main_pid = int(raw_pid)

    if not exec_start_prop:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Missing ExecStart property from systemctl show for " + service,
            {"service": service, "MainPID": main_pid},
        )

    # 3. Inspect /proc/<MainPID>/cmdline + /proc/<MainPID>/cwd and hash ACTUAL executed file
    cmdline, cwd = _read_proc_cmdline_and_cwd(
        proc_root,
        main_pid,
        stage=STAGE_POST_VERIFY,
        exit_code=EXIT_POST_VERIFY,
    )
    try:
        actual_exec_path = _resolve_executed_path_from_cmdline(cmdline, cwd)
    except ValueError as exc:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Unable to resolve executed file from /proc/" + str(main_pid) + "/cmdline: " + str(exc),
            {"pid": main_pid, "cmdline": cmdline, "cwd": cwd},
        )

    if actual_exec_path != expected_exec_path:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Running process executes unexpected path: " + actual_exec_path,
            {
                "pid": main_pid,
                "cmdline": cmdline,
                "cwd": cwd,
                "actual_executed_path": actual_exec_path,
                "expected_executed_path": expected_exec_path,
            },
        )

    actual_exec_file = Path(actual_exec_path)
    if not actual_exec_file.is_file():
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Resolved executed file does not exist: " + actual_exec_path,
            {"pid": main_pid, "actual_executed_path": actual_exec_path},
        )

    try:
        actual_exec_sha, actual_exec_size = _sha256_file(actual_exec_file)
    except OSError as exc:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Failed to hash actual executed file " + actual_exec_path + ": " + str(exc),
            {"actual_executed_path": actual_exec_path},
        )

    if actual_exec_sha != expected_exec_sha:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Actual executed file SHA-256 mismatch for " + actual_exec_path,
            {
                "pid": main_pid,
                "actual_executed_path": actual_exec_path,
                "expected_sha256": expected_exec_sha,
                "actual_sha256": actual_exec_sha,
            },
        )

    # 4. Mandatory health URL check
    health_url = plan.get("health_url")
    if not health_url:
        raise DeployStageError(
            STAGE_POST_VERIFY,
            EXIT_POST_VERIFY,
            "Missing mandatory health_url in post_verify",
        )
    health_result = _check_health_url(
        health_url=str(health_url),
        timeout=health_timeout,
        retries=health_retries,
        retry_delay=health_retry_delay,
    )

    # 5. Live DB PRAGMA quick_check
    db_checks: List[Dict[str, Any]] = []
    for db_spec in plan["databases"]:
        db_name = db_spec["name"]
        db_path = Path(db_spec["path"])
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _open_sqlite_readonly(db_path)
            qc_rows = conn.execute("PRAGMA quick_check").fetchall()
            qc_vals = [str(r[0]) for r in qc_rows]
        except sqlite3.Error as exc:
            raise DeployStageError(
                STAGE_POST_VERIFY,
                EXIT_POST_VERIFY,
                "Live DB PRAGMA quick_check failed for " + db_name + ": " + str(exc),
                {"db_name": db_name, "path": str(db_path)},
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

        if qc_vals != ["ok"]:
            raise DeployStageError(
                STAGE_POST_VERIFY,
                EXIT_POST_VERIFY,
                "Live DB PRAGMA quick_check returned non-ok for " + db_name,
                {"db_name": db_name, "path": str(db_path), "quick_check": qc_vals},
            )

        db_checks.append({"name": db_name, "path": str(db_path), "quick_check": "ok"})

    return {
        "service": service,
        "active_state": active_state,
        "main_pid": main_pid,
        "exec_start": exec_start_prop,
        "cmdline": cmdline,
        "cwd": cwd,
        "actual_executed_path": actual_exec_path,
        "actual_executed_sha256": actual_exec_sha,
        "actual_executed_size_bytes": actual_exec_size,
        "health": health_result,
        "db_quick_checks": db_checks,
    }


def run_deploy(
    manifest_path: Path,
    backup_root: Path,
    service: Optional[str] = None,
    systemctl_bin: str = "systemctl",
    proc_root: Path = Path("/proc"),
    health_url: Optional[str] = None,
    hubbot_db: Optional[str] = None,
    health_timeout: float = 5.0,
    health_retries: int = 3,
    health_retry_delay: float = 0.5,
    dry_run: bool = False,
    profile: str = DEFAULT_PROFILE,
    lock_file: Optional[Path] = None,
    fault_hook: Optional[Callable[[str, Dict[str, Any]], None]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Run all fail-closed deployment stages and return (exit_code, report_dict)."""
    effective_lock_path = lock_file if lock_file is not None else (backup_root / DEFAULT_LOCK_FILENAME)
    state: Dict[str, Any] = {
        "files_replaced": 0,
        "files_rolled_back": 0,
        "restarts_invoked": 0,
        "completed_stages": [],
        "backup_dir": None,
        "backup_manifest_path": None,
        "lock_file": str(effective_lock_path),
    }
    current_stage = STAGE_ACQUIRE_LOCK
    current_exit = EXIT_LOCK_CONTENTION
    lock_fh: Any = None
    fence: Optional[_AdmissionFence] = None
    preflight_info: Optional[Dict[str, Any]] = None
    exit_code_out = EXIT_OK
    report: Dict[str, Any] = {}

    # Deterministic SIGTERM / SIGINT signal handling (main thread only)
    signal_guard: Dict[str, Any] = {"in_cleanup": False, "signals_received": []}
    prev_sigterm: Any = None
    prev_sigint: Any = None
    signals_installed = False

    def _handle_termination_signal(signum: int, _frame: Any) -> None:
        sig_name = "SIGTERM" if signum == signal.SIGTERM else ("SIGINT" if signum == signal.SIGINT else str(signum))
        signal_guard["signals_received"].append(sig_name)
        if signal_guard["in_cleanup"]:
            # Never abort active DB-fence rollback, code rollback, or fence_service recovery mid-cleanup
            return
        signal_guard["in_cleanup"] = True
        sig_exit = EXIT_SIGTERM if signum == signal.SIGTERM else (EXIT_SIGINT if signum == signal.SIGINT else (128 + signum))
        raise DeployInterruptedError(sig_name, signum, sig_exit)

    if threading.current_thread() is threading.main_thread():
        try:
            prev_sigterm = signal.signal(signal.SIGTERM, _handle_termination_signal)
            prev_sigint = signal.signal(signal.SIGINT, _handle_termination_signal)
            signals_installed = True
        except (ValueError, OSError):
            signals_installed = False

    try:
        if not str(backup_root).strip():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "backup_root must be a non-empty directory path",
            )

        # Stage 0: acquire exclusive non-blocking fcntl.flock lock
        current_stage = STAGE_ACQUIRE_LOCK
        current_exit = EXIT_LOCK_CONTENTION
        lock_fh = _acquire_deploy_lock(effective_lock_path)

        # Stage 1: validate_manifest
        current_stage = STAGE_VALIDATE_MANIFEST
        current_exit = EXIT_VALIDATE_MANIFEST
        plan = stage_validate_manifest(
            manifest_path=manifest_path,
            service_override=service,
            health_url_override=health_url,
            hubbot_db_override=hubbot_db,
            backup_root=str(backup_root),
            profile=profile,
        )
        state["completed_stages"].append(STAGE_VALIDATE_MANIFEST)

        # Stage 2: preflight_checks (disk + live systemd ExecStart + live DB required_tables + canonical ID + hubbot_jobs)
        current_stage = STAGE_PREFLIGHT_CHECKS
        current_exit = EXIT_PREFLIGHT_CHECKS
        preflight_info = stage_preflight_checks(
            plan=plan,
            backup_root=backup_root,
            systemctl_bin=systemctl_bin,
            proc_root=proc_root,
        )
        state["completed_stages"].append(STAGE_PREFLIGHT_CHECKS)

        # Verify initial fence_service state strictly active (and acquire fence unless --dry-run)
        current_stage = STAGE_ADMISSION_FENCE
        current_exit = EXIT_ADMISSION_FENCE
        fence = _AdmissionFence(
            plan=plan,
            systemctl_bin=systemctl_bin,
            state=state,
            fault_hook=fault_hook,
            health_timeout=health_timeout,
            health_retries=health_retries,
            health_retry_delay=health_retry_delay,
        )
        if dry_run:
            fence.dry_run_validated_only = True
            fence.verify_initial_active()
        else:
            fence.acquire()

        # Stage 3: backup_and_verify (+ mandatory read-only restore_open) while fence is held
        current_stage = STAGE_BACKUP_AND_VERIFY
        current_exit = EXIT_BACKUP_AND_VERIFY
        backup_manifest = stage_backup_and_verify(
            plan=plan,
            backup_root=backup_root,
            state=state,
            fault_hook=fault_hook,
        )
        state["completed_stages"].append(STAGE_BACKUP_AND_VERIFY)

        # HARD GATE: Verify all 3 pre-apply stages completed before any file mutation
        if state["completed_stages"] != [
            STAGE_VALIDATE_MANIFEST,
            STAGE_PREFLIGHT_CHECKS,
            STAGE_BACKUP_AND_VERIFY,
        ]:
            raise DeployStageError(
                STAGE_BACKUP_AND_VERIFY,
                EXIT_BACKUP_AND_VERIFY,
                "Hard gate violation: pre-apply stages did not complete cleanly",
                {"completed_stages": list(state["completed_stages"])},
            )

        if dry_run:
            exit_code_out = EXIT_OK
            report = {
                "ok": True,
                "exit_code": EXIT_OK,
                "failed_stage": None,
                "error": None,
                "dry_run": True,
                "profile": plan["profile"],
                "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
                "lock_file": state["lock_file"],
                "files_replaced": state["files_replaced"],
                "files_rolled_back": state["files_rolled_back"],
                "restarts_invoked": state["restarts_invoked"],
                "completed_stages": list(state["completed_stages"]),
                "skipped_stages": [
                    STAGE_APPLY_FILES,
                    STAGE_RESTART_SERVICE,
                    STAGE_POST_VERIFY,
                ],
                "backup_dir": state["backup_dir"],
                "backup_manifest_path": state["backup_manifest_path"],
                "admission_fence": {
                    "mode": plan["admission_fence"]["mode"],
                    "fence_service": plan["admission_fence"].get("fence_service"),
                    "canonical_hubbot_db": plan["hubbot_db_path"],
                    "canonical_identity": plan["canonical_hubbot_identity"],
                    "fence_acquired": False,
                    "dry_run_validated_only": True,
                },
                "preflight": preflight_info,
                "resolved_live_db_identities": preflight_info["resolved_live_db_identities"],
                "pre_deploy_target_file_hashes": preflight_info["pre_deploy_target_file_hashes"],
                "hubbot_continuity_pre": preflight_info["hubbot_continuity_pre"],
                "hubbot_continuity_post": None,
                "waiting_jobs_preserved": None,
                "backup_summary": {
                    "databases": len(backup_manifest["databases"]),
                    "files": len(backup_manifest["files"]),
                },
            }
        else:
            # Assert admission fence STILL held before Stage 4
            assert fence is not None
            current_stage = STAGE_ADMISSION_FENCE
            current_exit = EXIT_ADMISSION_FENCE
            fence.assert_held("before_apply")

            # Stage 4: apply_files (atomic multi-file staging + code-only rollback on mid-swap failure)
            current_stage = STAGE_APPLY_FILES
            current_exit = EXIT_APPLY_FILES
            applied_files = stage_apply_files(
                plan=plan,
                state=state,
                fault_hook=fault_hook,
                fence=fence,
            )
            state["completed_stages"].append(STAGE_APPLY_FILES)

            # Stage 5: restart_service (re-asserts fence before restart; rolls back code on breach)
            current_stage = STAGE_RESTART_SERVICE
            current_exit = EXIT_RESTART_SERVICE
            restart_info = stage_restart_service(
                plan=plan,
                systemctl_bin=systemctl_bin,
                state=state,
                fence=fence,
            )
            state["completed_stages"].append(STAGE_RESTART_SERVICE)

            # Stage 6: post_verify (runs while BEGIN IMMEDIATE is STILL held when target != fence_service)
            current_stage = STAGE_POST_VERIFY
            current_exit = EXIT_POST_VERIFY
            post_verify_info = stage_post_verify(
                plan=plan,
                systemctl_bin=systemctl_bin,
                proc_root=proc_root,
                health_timeout=health_timeout,
                health_retries=health_retries,
                health_retry_delay=health_retry_delay,
            )
            if not restart_info.get("same_as_fence_service"):
                fence.health_verified_under_fence = True
            else:
                fence.fence_readiness_ok = True
                if fence.fence_health_url is not None and fence.fence_health_url != plan.get("health_url"):
                    readiness_ok, readiness_err, health_res = fence._poll_fence_health_url()
                    fence.fence_health_result = health_res
                    if not readiness_ok:
                        fence.fence_readiness_ok = False
                        fence.fence_recovery_ok = False
                        fence.fence_recovery_error = (
                            "fence_service "
                            + fence.fence_service
                            + " fence_health_url readiness failed ("
                            + str(fence.fence_health_url)
                            + "): "
                            + str(readiness_err)
                        )
                        fence.manual_action_required = True
                        raise DeployStageError(
                            STAGE_FENCE_RECOVERY,
                            EXIT_FENCE_RECOVERY_FAILED,
                            fence.fence_recovery_error,
                            {
                                "fence_service": fence.fence_service,
                                "fence_health_url": fence.fence_health_url,
                                "fence_health_result": health_res,
                                "fence_recovery_ok": False,
                                "fence_readiness_ok": False,
                                "fence_service_final_state": fence.fence_service_final_state,
                                "manual_action_required": True,
                            },
                        )
            state["completed_stages"].append(STAGE_POST_VERIFY)

            # Release BEGIN IMMEDIATE, restart fence_service, and verify fence_health_url AFTER post_verify
            if not restart_info.get("same_as_fence_service"):
                current_stage = STAGE_FENCE_RECOVERY
                current_exit = EXIT_FENCE_RECOVERY_FAILED
                fence.resume_after_target_restart(target_service=plan["exec_check"]["service"])

            # Post-recovery read-only hubbot continuity snapshot (waiting_jobs + hubbot_pending_report_inbox)
            current_stage = STAGE_POST_VERIFY
            current_exit = EXIT_POST_VERIFY
            hubbot_continuity_post = _snapshot_hubbot_continuity(
                hubbot_db_path=str(plan["hubbot_db_path"]),
                stage=STAGE_POST_VERIFY,
                exit_code=EXIT_POST_VERIFY,
            )
            waiting_jobs_preserved = _waiting_jobs_preserved(
                preflight_info["hubbot_continuity_pre"],
                hubbot_continuity_post,
            )
            post_verify_info["hubbot_continuity_post"] = hubbot_continuity_post
            post_verify_info["waiting_jobs_preserved"] = waiting_jobs_preserved

            exit_code_out = EXIT_OK
            report = {
                "ok": True,
                "exit_code": EXIT_OK,
                "failed_stage": None,
                "error": None,
                "interrupted_by_signal": None,
                "dry_run": False,
                "profile": plan["profile"],
                "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
                "lock_file": state["lock_file"],
                "files_replaced": state["files_replaced"],
                "files_rolled_back": state["files_rolled_back"],
                "restarts_invoked": state["restarts_invoked"],
                "completed_stages": list(state["completed_stages"]),
                "backup_dir": state["backup_dir"],
                "backup_manifest_path": state["backup_manifest_path"],
                "preflight": preflight_info,
                "resolved_live_db_identities": preflight_info["resolved_live_db_identities"],
                "pre_deploy_target_file_hashes": preflight_info["pre_deploy_target_file_hashes"],
                "hubbot_continuity_pre": preflight_info["hubbot_continuity_pre"],
                "hubbot_continuity_post": hubbot_continuity_post,
                "waiting_jobs_preserved": waiting_jobs_preserved,
                "applied_files": applied_files,
                "restart": restart_info,
                "post_verify": post_verify_info,
            }

    except DeployInterruptedError as sig_exc:
        signal_guard["in_cleanup"] = True
        rollback_details: Optional[Dict[str, Any]] = sig_exc.rollback_details
        if (
            rollback_details is None
            and int(state["restarts_invoked"]) == 0
            and int(state["files_replaced"]) > 0
            and int(state["files_rolled_back"]) == 0
        ):
            rollback_ctx = state.get("apply_rollback_ctx")
            if isinstance(rollback_ctx, dict):
                rolled_back_files, rollback_errors = _rollback_replaced_code_files(
                    replaced_indices=rollback_ctx["replaced_indices"],
                    snapshots=rollback_ctx["snapshots"],
                    forbidden_db_paths=rollback_ctx["forbidden_db_paths"],
                )
                state["files_rolled_back"] = len(rolled_back_files)
                rollback_details = {
                    "rolled_back_files": rolled_back_files,
                    "rollback_errors": rollback_errors,
                    "rollback_succeeded": len(rollback_errors) == 0,
                    "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
                    "databases_touched": [],
                }
        exit_code_out = sig_exc.exit_code
        sig_details: Dict[str, Any] = {
            "signal": sig_exc.signal_name,
            "signum": sig_exc.signum,
            "stage": current_stage,
            "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
        }
        if rollback_details is not None:
            sig_details.update(rollback_details)
        report = {
            "ok": False,
            "exit_code": sig_exc.exit_code,
            "failed_stage": current_stage,
            "error": str(sig_exc),
            "interrupted_by_signal": sig_exc.signal_name,
            "dry_run": dry_run,
            "profile": profile,
            "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
            "lock_file": state["lock_file"],
            "files_replaced": state["files_replaced"],
            "files_rolled_back": state["files_rolled_back"],
            "restarts_invoked": state["restarts_invoked"],
            "completed_stages": list(state["completed_stages"]),
            "backup_dir": state["backup_dir"],
            "backup_manifest_path": state["backup_manifest_path"],
            "details": sig_details,
        }
    except DeployStageError as exc:
        signal_guard["in_cleanup"] = True
        exit_code_out = exc.exit_code
        report = {
            "ok": False,
            "exit_code": exc.exit_code,
            "failed_stage": exc.stage,
            "error": exc.message,
            "interrupted_by_signal": None,
            "dry_run": dry_run,
            "profile": profile,
            "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
            "lock_file": state["lock_file"],
            "files_replaced": state["files_replaced"],
            "files_rolled_back": state["files_rolled_back"],
            "restarts_invoked": state["restarts_invoked"],
            "completed_stages": list(state["completed_stages"]),
            "backup_dir": state["backup_dir"],
            "backup_manifest_path": state["backup_manifest_path"],
            "details": exc.details,
        }
    except Exception as exc:  # pragma: no cover - defensive fail-closed catchall
        signal_guard["in_cleanup"] = True
        exit_code_out = current_exit
        report = {
            "ok": False,
            "exit_code": current_exit,
            "failed_stage": current_stage,
            "error": "Unexpected error in " + current_stage + ": " + str(exc),
            "interrupted_by_signal": None,
            "dry_run": dry_run,
            "profile": profile,
            "db_auto_restore_forbidden": DB_AUTO_RESTORE_FORBIDDEN,
            "lock_file": state["lock_file"],
            "files_replaced": state["files_replaced"],
            "files_rolled_back": state["files_rolled_back"],
            "restarts_invoked": state["restarts_invoked"],
            "completed_stages": list(state["completed_stages"]),
            "backup_dir": state["backup_dir"],
            "backup_manifest_path": state["backup_manifest_path"],
            "details": {"exception_type": type(exc).__name__},
        }
    finally:
        signal_guard["in_cleanup"] = True
        if "interrupted_by_signal" not in report:
            report["interrupted_by_signal"] = None
        if preflight_info is not None:
            if "resolved_live_db_identities" not in report:
                report["resolved_live_db_identities"] = preflight_info.get(
                    "resolved_live_db_identities"
                )
            if "pre_deploy_target_file_hashes" not in report:
                report["pre_deploy_target_file_hashes"] = preflight_info.get(
                    "pre_deploy_target_file_hashes"
                )
            if "hubbot_continuity_pre" not in report:
                report["hubbot_continuity_pre"] = preflight_info.get(
                    "hubbot_continuity_pre"
                )
        if fence is not None:
            fence.cleanup_in_finally()
            report["admission_fence"] = fence.summary()
            report["fence_initial_state"] = fence.fence_initial_state
            report["fence_stop_error"] = fence.fence_stop_error
            report["fence_recovery_attempted"] = fence.fence_recovery_attempted
            report["fence_recovery_ok"] = fence.fence_recovery_ok
            report["fence_readiness_ok"] = fence.fence_readiness_ok
            report["fence_recovery_error"] = fence.fence_recovery_error
            report["fence_service_final_state"] = fence.fence_service_final_state
            report["target_service_restarted"] = bool(int(state["restarts_invoked"]) > 0)
            report["manual_action_required"] = bool(fence.manual_action_required)
            # Fail-closed invariant: NEVER return rc=0 if fence recovery or readiness failed
            if fence.fence_recovery_attempted and (
                fence.fence_recovery_ok is False or fence.fence_readiness_ok is False
            ):
                report["ok"] = False
                report["manual_action_required"] = True
                if exit_code_out == EXIT_OK:
                    exit_code_out = EXIT_FENCE_RECOVERY_FAILED
                    report["exit_code"] = EXIT_FENCE_RECOVERY_FAILED
                    report["failed_stage"] = STAGE_FENCE_RECOVERY
                    report["error"] = (
                        fence.fence_recovery_error or "Fence service recovery or readiness failed"
                    )
        else:
            report["fence_initial_state"] = None
            report["fence_stop_error"] = None
            report["fence_recovery_attempted"] = False
            report["fence_recovery_ok"] = None
            report["fence_readiness_ok"] = None
            report["fence_recovery_error"] = None
            report["fence_service_final_state"] = None
            report["target_service_restarted"] = bool(int(state["restarts_invoked"]) > 0)
            report["manual_action_required"] = False
        _release_deploy_lock(lock_fh)
        if signals_installed:
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
                signal.signal(signal.SIGINT, prev_sigint)
            except (ValueError, OSError):
                pass

    return exit_code_out, report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fail-closed A1 deployment preflight, verified backup, atomic multi-file apply, "
            "and post-verify guard. Enforces strict A1 profile, exclusive flock concurrency lock, "
            "canonical hubbot_db_path identity verification, mandatory admission/claim fence "
            "(quiesce_service + strict systemd state allowlist + fence_health_url readiness + "
            "SQLite BEGIN IMMEDIATE), and pre-deploy systemd ExecStart verification."
        ),
        epilog=(
            "INVARIANT (db_auto_restore_forbidden=true): This tool NEVER auto-restores production "
            "SQLite databases from past snapshots. On mid-swap failure, only already-replaced code "
            "files are rolled back from code-pre-deploy/ and systemctl restart is never invoked."
        ),
    )
    parser.add_argument(
        "--manifest",
        required=True,
        help="Path to deployment manifest JSON file.",
    )
    parser.add_argument(
        "--backup-root",
        required=True,
        help="Directory under which timestamped mode-0700 backup directories are created.",
    )
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        choices=list(ALLOWED_PROFILES),
        help="Deployment safety profile (default: a1; enforces all mandatory A1 fail-closed checks).",
    )
    parser.add_argument(
        "--lock-file",
        default=None,
        help="Optional path for exclusive non-blocking flock file (default: <backup_root>/.a1-safe-deploy.lock).",
    )
    parser.add_argument(
        "--service",
        default=None,
        help="Optional systemd service name (must match exec_check.service if both specified).",
    )
    parser.add_argument(
        "--systemctl-bin",
        default="systemctl",
        help="Path to systemctl binary (default: systemctl).",
    )
    parser.add_argument(
        "--proc-root",
        default="/proc",
        help="Root directory for procfs inspection (default: /proc).",
    )
    parser.add_argument(
        "--health-url",
        default=None,
        help="HTTP(S) health endpoint URL checked for HTTP 200 in post_verify (required here or in manifest).",
    )
    parser.add_argument(
        "--hubbot-db",
        default=None,
        help=(
            "Optional path for hubbot-rust.db (must match canonical (realpath, st_dev, st_ino) "
            "identity of the backed-up hubbot-rust.db in databases[])."
        ),
    )
    parser.add_argument(
        "--health-timeout",
        type=float,
        default=5.0,
        help="Timeout in seconds for each health URL check attempt (default: 5.0).",
    )
    parser.add_argument(
        "--health-retries",
        type=int,
        default=3,
        help="Number of attempts for health URL check (default: 3).",
    )
    parser.add_argument(
        "--health-retry-delay",
        type=float,
        default=0.5,
        help="Delay in seconds between health check retries (default: 0.5).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run lock, validate_manifest, preflight_checks, and backup_and_verify only; skip apply/restart/post_verify.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    lock_file_path = Path(args.lock_file) if args.lock_file else None
    exit_code, report = run_deploy(
        manifest_path=Path(args.manifest),
        backup_root=Path(args.backup_root),
        service=args.service,
        systemctl_bin=args.systemctl_bin,
        proc_root=Path(args.proc_root),
        health_url=args.health_url,
        hubbot_db=args.hubbot_db,
        health_timeout=args.health_timeout,
        health_retries=args.health_retries,
        health_retry_delay=args.health_retry_delay,
        dry_run=bool(args.dry_run),
        profile=str(args.profile),
        lock_file=lock_file_path,
    )
    sys.stdout.write(json.dumps(report, indent=2, sort_keys=True) + "\n")
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
