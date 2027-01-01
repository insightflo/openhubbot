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
  `health_url`, explicit `min_free_bytes > 0`, and non-empty `backup_extra_files`).
- Pre-deploy live systemd `ExecStart` (and active `/proc/<MainPID>/cmdline` + `cwd`)
  verified against `expected_executed_path` BEFORE any file write or restart.
- Multi-file atomic staging (stage + fsync ALL target temp files before ANY replace)
  with pre-deploy copies under `<backup_dir>/code-pre-deploy/` and immediate code-only
  rollback on mid-swap failure.
- Production SQLite databases are NEVER auto-restored from past snapshots
  (`db_auto_restore_forbidden: true`).

Stage ordering (strictly fail-closed; ANY pre-apply failure aborts with
files_replaced=0 and restarts_invoked=0):
  Stage 0: acquire_lock       (exit 11)
  Stage 1: validate_manifest  (exit 10)
  Stage 2: preflight_checks   (exit 20)
  Stage 3: backup_and_verify  (exit 30; restore_open sub-stage exit 31)
  --- HARD GATE (Stages 0, 1, 2, AND 3 must all succeed 100%) ---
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
import sqlite3
import stat
import subprocess
import sys
import tempfile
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
EXIT_BACKUP_AND_VERIFY = 30
EXIT_RESTORE_OPEN = 31
EXIT_APPLY_FILES = 40
EXIT_RESTART_SERVICE = 50
EXIT_POST_VERIFY = 60

STAGE_ACQUIRE_LOCK = "acquire_lock"
STAGE_VALIDATE_MANIFEST = "validate_manifest"
STAGE_PREFLIGHT_CHECKS = "preflight_checks"
STAGE_BACKUP_AND_VERIFY = "backup_and_verify"
STAGE_RESTORE_OPEN = "restore_open"
STAGE_APPLY_FILES = "apply_files"
STAGE_RESTART_SERVICE = "restart_service"
STAGE_POST_VERIFY = "post_verify"

DEFAULT_PROFILE = "a1"
ALLOWED_PROFILES = ("a1",)
DEFAULT_REQUIRED_DB_NAMES = ("peers.db", "hubbot-rust.db")
DEFAULT_LOCK_FILENAME = ".a1-safe-deploy.lock"
DB_AUTO_RESTORE_FORBIDDEN = True

IN_FLIGHT_JOB_STATUSES = ("running", "queued", "in_progress")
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

        resolved_db_path = str(db_path.resolve())
        db_spec = {
            "name": db_name,
            "path": resolved_db_path,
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

    # 3. Validate hubbot_db_path (explicit override/manifest, or resolved from hubbot-rust.db in databases)
    hubbot_db_path: Optional[str] = None
    if hubbot_db_override is not None:
        raw_hubbot_db: Any = hubbot_db_override
    elif raw_manifest.get("hubbot_db_path") is not None:
        raw_hubbot_db = raw_manifest.get("hubbot_db_path")
    elif "hubbot-rust.db" in db_by_name:
        raw_hubbot_db = db_by_name["hubbot-rust.db"]["path"]
    else:
        raw_hubbot_db = None

    if raw_hubbot_db is not None:
        hdb_str = _validate_non_empty_str(raw_hubbot_db, "hubbot_db_path")
        hdb_path = Path(hdb_str)
        if not hdb_path.is_file():
            raise DeployStageError(
                STAGE_VALIDATE_MANIFEST,
                EXIT_VALIDATE_MANIFEST,
                "hubbot_db_path does not exist: " + hdb_str,
                {"hubbot_db_path": hdb_str},
            )
        hubbot_db_path = str(hdb_path.resolve())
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
    h_url = _validate_non_empty_str(raw_health, "health_url")
    if not (h_url.startswith("http://") or h_url.startswith("https://")):
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "health_url must start with http:// or https://",
            {"health_url": h_url},
        )
    parsed_url = urllib.parse.urlparse(h_url)
    if not parsed_url.netloc:
        raise DeployStageError(
            STAGE_VALIDATE_MANIFEST,
            EXIT_VALIDATE_MANIFEST,
            "health_url must include a valid host",
            {"health_url": h_url},
        )
    effective_health_url = h_url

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

    # 3. If service is currently active, ALSO verify /proc/<MainPID>/cmdline + /proc/<MainPID>/cwd
    try:
        active_proc = _run_systemctl(systemctl_bin, ["is-active", service], timeout=30.0)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "Failed to query systemctl is-active for " + service + ": " + str(exc),
            {"service": service},
        )

    active_state = active_proc.stdout.strip()
    live_proc_info: Optional[Dict[str, Any]] = None
    if active_proc.returncode == 0 and active_state == "active":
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
        live_proc_info = {
            "main_pid": main_pid,
            "cmdline": cmdline,
            "cwd": cwd,
            "actual_proc_executed_path": live_proc_exec_path,
        }
    elif not active_state:
        raise DeployStageError(
            STAGE_PREFLIGHT_CHECKS,
            EXIT_PREFLIGHT_CHECKS,
            "systemctl is-active returned empty state with rc=" + str(active_proc.returncode),
            {"service": service, "returncode": active_proc.returncode, "stderr": active_proc.stderr.strip()},
        )

    return {
        "service": service,
        "exec_start": exec_start_raw,
        "working_directory": working_dir_raw,
        "actual_systemd_executed_path": actual_systemd_exec_path,
        "expected_executed_path": expected_exec_path,
        "service_active_state": active_state,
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

    # 4. Check hubbot_jobs idle
    hubbot_db_path_str = plan.get("hubbot_db_path")
    if hubbot_db_path_str:
        conn = None
        try:
            conn = _open_sqlite_readonly(Path(hubbot_db_path_str))
            table_row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'hubbot_jobs'"
            ).fetchone()
            if table_row is None:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "hubbot_jobs table missing in " + hubbot_db_path_str,
                    {"hubbot_db_path": hubbot_db_path_str},
                )

            cols = [
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(hubbot_jobs)").fetchall()
            ]
            if "status" not in cols:
                raise DeployStageError(
                    STAGE_PREFLIGHT_CHECKS,
                    EXIT_PREFLIGHT_CHECKS,
                    "hubbot_jobs table missing 'status' column in " + hubbot_db_path_str,
                    {"hubbot_db_path": hubbot_db_path_str, "columns": cols},
                )

            if "id" in cols:
                id_col = "id"
            elif "job_id" in cols:
                id_col = "job_id"
            else:
                id_col = "rowid"

            query = (
                "SELECT "
                + id_col
                + " AS job_id, status FROM hubbot_jobs "
                + "WHERE LOWER(COALESCE(status, '')) IN ('running', 'queued', 'in_progress') "
                + "ORDER BY "
                + id_col
            )
            rows = conn.execute(query).fetchall()
            in_flight = [
                {"job_id": row["job_id"], "status": str(row["status"])}
                for row in rows
            ]
        except DeployStageError:
            raise
        except sqlite3.Error as exc:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Failed to query hubbot_jobs in " + hubbot_db_path_str + ": " + str(exc),
                {"hubbot_db_path": hubbot_db_path_str},
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass

        preflight_info["in_flight_jobs"] = in_flight
        if len(in_flight) > 0:
            raise DeployStageError(
                STAGE_PREFLIGHT_CHECKS,
                EXIT_PREFLIGHT_CHECKS,
                "Aborting deploy: active in-flight hubbot_jobs detected (" + str(len(in_flight)) + ")",
                {"hubbot_db_path": hubbot_db_path_str, "in_flight_jobs": in_flight},
            )

    return preflight_info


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
            src_conn.backup(dst_conn)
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
    except Exception:
        # Clean up ALL staged temp files before aborting (0 destinations touched)
        for item in staged_items:
            t_path = item.get("tmp_path")
            if t_path is not None:
                try:
                    os.unlink(t_path)
                except OSError:
                    pass
        raise

    # Phase 4C: Atomic replacement loop; on ANY mid-swap error, immediately roll back ONLY replaced code files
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

    return applied


def stage_restart_service(
    plan: Dict[str, Any],
    systemctl_bin: str,
    state: Dict[str, Any],
) -> Dict[str, Any]:
    """Stage 5: Restart target systemd service."""
    service = plan["exec_check"]["service"]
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
        "returncode": proc.returncode,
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

        # Stage 2: preflight_checks (disk + live systemd ExecStart + live DB required_tables + hubbot_jobs)
        current_stage = STAGE_PREFLIGHT_CHECKS
        current_exit = EXIT_PREFLIGHT_CHECKS
        preflight_info = stage_preflight_checks(
            plan=plan,
            backup_root=backup_root,
            systemctl_bin=systemctl_bin,
            proc_root=proc_root,
        )
        state["completed_stages"].append(STAGE_PREFLIGHT_CHECKS)

        # Stage 3: backup_and_verify (+ mandatory read-only restore_open)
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
                "preflight": preflight_info,
                "backup_summary": {
                    "databases": len(backup_manifest["databases"]),
                    "files": len(backup_manifest["files"]),
                },
            }
            return EXIT_OK, report

        # Stage 4: apply_files (atomic multi-file staging + code-only rollback on mid-swap failure)
        current_stage = STAGE_APPLY_FILES
        current_exit = EXIT_APPLY_FILES
        applied_files = stage_apply_files(
            plan=plan,
            state=state,
            fault_hook=fault_hook,
        )
        state["completed_stages"].append(STAGE_APPLY_FILES)

        # Stage 5: restart_service
        current_stage = STAGE_RESTART_SERVICE
        current_exit = EXIT_RESTART_SERVICE
        restart_info = stage_restart_service(
            plan=plan,
            systemctl_bin=systemctl_bin,
            state=state,
        )
        state["completed_stages"].append(STAGE_RESTART_SERVICE)

        # Stage 6: post_verify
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
        state["completed_stages"].append(STAGE_POST_VERIFY)

        report = {
            "ok": True,
            "exit_code": EXIT_OK,
            "failed_stage": None,
            "error": None,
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
            "applied_files": applied_files,
            "restart": restart_info,
            "post_verify": post_verify_info,
        }
        return EXIT_OK, report

    except DeployStageError as exc:
        report = {
            "ok": False,
            "exit_code": exc.exit_code,
            "failed_stage": exc.stage,
            "error": exc.message,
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
        return exc.exit_code, report
    except Exception as exc:  # pragma: no cover - defensive fail-closed catchall
        report = {
            "ok": False,
            "exit_code": current_exit,
            "failed_stage": current_stage,
            "error": "Unexpected error in " + current_stage + ": " + str(exc),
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
        return current_exit, report
    finally:
        _release_deploy_lock(lock_fh)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fail-closed A1 deployment preflight, verified backup, atomic multi-file apply, "
            "and post-verify guard. Enforces strict A1 profile, exclusive flock concurrency lock, "
            "and pre-deploy systemd ExecStart verification."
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
        help="Optional override path for hubbot-rust.db to check in-flight hubbot_jobs.",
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
