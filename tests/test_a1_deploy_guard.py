#!/usr/bin/env python3
"""Comprehensive fault-injection, end-to-end, and Python 3.9 AST tests for A1 fail-closed deploy guard."""

import ast
import fcntl
import hashlib
import http.server
import importlib.util
import io
import json
import os
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import tokenize
import unittest
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "a1_safe_deploy.py"
WRAPPER_SCRIPT = REPO_ROOT / "scripts" / "a1_safe_deploy.sh"


def _load_deploy_module() -> Any:
    spec = importlib.util.spec_from_file_location("a1_safe_deploy_mod", str(DEPLOY_SCRIPT))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DEPLOY_MOD = _load_deploy_module()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_path(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


class _SyntheticA1Env:
    """Self-contained synthetic A1 fixture with SQLite DBs, files, fake systemctl, and /proc."""

    def __init__(
        self,
        tmp_dir: Path,
        health_url: str = "http://127.0.0.1:18999/health",
        fence_health_url: Optional[str] = None,
        journal_mode: str = "WAL",
    ) -> None:
        self.root = tmp_dir
        self.app_dir = tmp_dir / "app"
        self.stage_dir = tmp_dir / "stage"
        self.db_dir = tmp_dir / "dbs"
        self.backup_root = tmp_dir / "backups"
        self.proc_root = tmp_dir / "proc"
        self.bin_dir = tmp_dir / "bin"
        self.systemd_dir = tmp_dir / "systemd"
        self.systemd_state_dir = tmp_dir / "systemd-state"
        self.service = "peers-broker.service"
        self.fence_service = "peers-hubbot.service"
        self.main_pid = 4242
        self.health_url = health_url
        self.fence_health_url = fence_health_url if fence_health_url is not None else health_url
        self.journal_mode = journal_mode

        for d in (
            self.app_dir,
            self.stage_dir,
            self.db_dir,
            self.backup_root,
            self.proc_root,
            self.bin_dir,
            self.systemd_dir,
            self.systemd_state_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        # Pre-deploy live files
        self.dest_broker = self.app_dir / "broker.ts"
        self.dest_org = self.app_dir / "org_corrections.ts"
        self.extra_env = self.app_dir / "hub.env"
        self.unit_file = self.systemd_dir / self.service

        self.v1_broker_bytes = b"// broker v1 live\nexport const VERSION = '1.0.0';\n"
        self.v1_org_bytes = b"// org_corrections v1 live\nexport const MODE = 'v1';\n"
        self.hub_env_bytes = b"PEERS_PORT=7899\nPEERS_MODE=prod\n"
        self.unit_file_bytes = (
            b"[Unit]\nDescription=Peers Broker\n[Service]\n"
            + b"WorkingDirectory="
            + str(self.app_dir).encode("utf-8")
            + b"\nExecStart=/usr/local/bin/bun run broker.ts\n"
        )

        self.dest_broker.write_bytes(self.v1_broker_bytes)
        os.chmod(str(self.dest_broker), 0o640)
        self.dest_org.write_bytes(self.v1_org_bytes)
        os.chmod(str(self.dest_org), 0o644)
        self.extra_env.write_bytes(self.hub_env_bytes)
        self.unit_file.write_bytes(self.unit_file_bytes)

        # Candidate v2 staged files
        self.src_broker = self.stage_dir / "broker.ts"
        self.src_org = self.stage_dir / "org_corrections.ts"
        self.v2_broker_bytes = b"// broker v2 deployed\nexport const VERSION = '2.0.0';\n"
        self.v2_org_bytes = b"// org_corrections v2 deployed\nexport const MODE = 'v2';\n"
        self.src_broker.write_bytes(self.v2_broker_bytes)
        self.src_org.write_bytes(self.v2_org_bytes)

        # Real SQLite DBs: peers.db + hubbot-rust.db (configurable journal_mode: WAL or DELETE)
        self.peers_db = self.db_dir / "peers.db"
        self.hubbot_db = self.db_dir / "hubbot-rust.db"
        self._init_peers_db()
        self._init_hubbot_db()

        # Synthetic /proc/<MainPID>
        self.set_proc_cmdline([b"/usr/local/bin/bun", b"run", b"broker.ts", b"--port", b"7899"], self.app_dir)

        # Fake systemctl logging EVERY call & tracking per-service state
        self.systemctl_log = tmp_dir / "systemctl.log"
        self.fake_systemctl = self.bin_dir / "systemctl"
        self.set_service_state(self.service, "active")
        self.set_service_state(self.fence_service, "active")
        self.set_fake_systemctl(
            active_state="active",
            main_pid=self.main_pid,
            exec_start="{ path=/usr/local/bin/bun ; argv[]=/usr/local/bin/bun run broker.ts ; ignore_errors=no }",
            working_directory=str(self.app_dir),
        )

        self.manifest_path = tmp_dir / "deploy-manifest.json"
        self.write_manifest(self.default_manifest())

    def _init_peers_db(self) -> None:
        conn = sqlite3.connect(str(self.peers_db))
        conn.execute("PRAGMA journal_mode=" + self.journal_mode)
        conn.execute("CREATE TABLE peers (id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        conn.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL)")
        conn.execute("INSERT INTO peers (id, name) VALUES ('p1', 'hubbot')")
        conn.execute("INSERT INTO messages (id, body) VALUES (1, 'hello'), (2, 'world')")
        conn.execute("INSERT INTO tasks (id, title) VALUES (1, 'guard-test')")
        conn.commit()
        conn.close()

    def _init_hubbot_db(self) -> None:
        conn = sqlite3.connect(str(self.hubbot_db))
        conn.execute("PRAGMA journal_mode=" + self.journal_mode)
        conn.execute(
            "CREATE TABLE hubbot_jobs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, "
            "status TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('done-job', 'completed')")
        conn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('old-fail', 'failed')")
        conn.commit()
        conn.close()

    def set_service_state(self, svc: str, state: str) -> None:
        (self.systemd_state_dir / (svc + ".state")).write_text(state + "\n", encoding="utf-8")

    def service_state(self, svc: str) -> str:
        p = self.systemd_state_dir / (svc + ".state")
        if not p.is_file():
            return "unknown"
        return p.read_text(encoding="utf-8").strip()

    def set_proc_cmdline(self, argv_bytes: List[bytes], cwd_dir: Path) -> None:
        pid_dir = self.proc_root / str(self.main_pid)
        pid_dir.mkdir(parents=True, exist_ok=True)
        (pid_dir / "cmdline").write_bytes(b"\x00".join(argv_bytes) + b"\x00")
        cwd_link = pid_dir / "cwd"
        if cwd_link.exists() or cwd_link.is_symlink():
            cwd_link.unlink()
        os.symlink(str(cwd_dir), str(cwd_link))

    def set_fake_systemctl(
        self,
        active_state: str = "active",
        main_pid: Optional[int] = None,
        exec_start: Optional[str] = None,
        working_directory: Optional[str] = None,
        on_restart_switch_proc_script: Optional[str] = None,
        fence_environment_file: Optional[str] = None,
        fence_environment_files: Optional[List[str]] = None,
        fence_environment: Optional[str] = None,
        target_environment_files: Optional[List[str]] = None,
        target_environment: Optional[str] = None,
        on_stop_shell: Optional[str] = None,
    ) -> None:
        pid_val = self.main_pid if main_pid is None else main_pid
        exec_val = (
            exec_start
            if exec_start is not None
            else "{ path=/usr/local/bin/bun ; argv[]=/usr/local/bin/bun run broker.ts ; ignore_errors=no }"
        )
        wd_val = str(self.app_dir) if working_directory is None else working_directory

        def _format_env_files(
            single: Optional[str],
            multi: Optional[List[str]],
        ) -> str:
            items: List[str] = []
            if single is not None:
                items.append(single)
            if multi is not None:
                items.extend(multi)
            formatted: List[str] = []
            for item in items:
                if "(ignore_errors=" in item:
                    formatted.append(item)
                else:
                    formatted.append(item + " (ignore_errors=no)")
            return "\n".join(formatted)

        fence_env_files_val = _format_env_files(fence_environment_file, fence_environment_files)
        if fence_environment is not None:
            fence_env_inline_val = fence_environment
        elif fence_environment_file is None and fence_environment_files is None:
            fence_env_inline_val = "HUBBOT_DB_PATH=" + str(self.hubbot_db)
        else:
            fence_env_inline_val = ""

        target_env_files_val = _format_env_files(None, target_environment_files)
        if target_environment is not None:
            target_env_inline_val = target_environment
        elif target_environment_files is None:
            target_env_inline_val = "CLAUDE_PEERS_DB=" + str(self.peers_db)
        else:
            target_env_inline_val = ""

        restart_hook_lines = ""
        if on_restart_switch_proc_script is not None:
            proc_cmdline_path = str(self.proc_root / str(pid_val) / "cmdline")
            restart_hook_lines = (
                '  printf "/usr/local/bin/bun\\0run\\0'
                + on_restart_switch_proc_script
                + '\\0" > "'
                + proc_cmdline_path
                + '"\n'
            )
        stop_hook_lines = ""
        if on_stop_shell is not None:
            stop_hook_lines = "  " + on_stop_shell + "\n"

        state_dir = str(self.systemd_state_dir)
        script = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'echo "$*" >> "' + str(self.systemctl_log) + '"\n'
            'STATE_DIR="' + state_dir + '"\n'
            'cmd="${1:-}"\n'
            'svc="${2:-}"\n'
            'if [[ "$cmd" == "restart" ]]; then\n'
            '  echo "active" > "${STATE_DIR}/${svc}.state"\n'
            + restart_hook_lines
            + "  exit 0\n"
            'elif [[ "$cmd" == "stop" ]]; then\n'
            '  echo "inactive" > "${STATE_DIR}/${svc}.state"\n'
            + stop_hook_lines
            + "  exit 0\n"
            'elif [[ "$cmd" == "start" ]]; then\n'
            '  echo "active" > "${STATE_DIR}/${svc}.state"\n'
            "  exit 0\n"
            'elif [[ "$cmd" == "is-active" ]]; then\n'
            '  st="' + active_state + '"\n'
            '  if [[ -f "${STATE_DIR}/${svc}.state" ]]; then\n'
            '    st="$(cat "${STATE_DIR}/${svc}.state")"\n'
            "  fi\n"
            '  echo "$st"\n'
            '  if [[ "$st" == "active" ]]; then exit 0; else exit 3; fi\n'
            'elif [[ "$cmd" == "show" ]]; then\n'
            "  prop=''\n"
            "  value_only=0\n"
            "  target_svc=''\n"
            "  shift\n"
            "  while [[ $# -gt 0 ]]; do\n"
            '    case "$1" in\n'
            '      -p) prop="${2:-}"; shift 2 ;;\n'
            '      --value) value_only=1; shift ;;\n'
            '      *) target_svc="$1"; shift ;;\n'
            "    esac\n"
            "  done\n"
            '  if [[ "$prop" == "ExecStart" && "$value_only" -eq 1 ]]; then\n'
            '    printf "%s\\n" ' + shlex.quote(exec_val) + "\n"
            '  elif [[ "$prop" == "WorkingDirectory" && "$value_only" -eq 1 ]]; then\n'
            '    printf "%s\\n" ' + shlex.quote(wd_val) + "\n"
            '  elif [[ "$prop" == "MainPID" && "$value_only" -eq 1 ]]; then\n'
            '    echo "' + str(pid_val) + '"\n'
            '  elif [[ "$prop" == "Environment" && "$value_only" -eq 1 ]]; then\n'
            '    if [[ "$target_svc" == "' + self.fence_service + '" ]]; then\n'
            '      printf "%s\\n" ' + shlex.quote(fence_env_inline_val) + "\n"
            '    elif [[ "$target_svc" == "' + self.service + '" ]]; then\n'
            '      printf "%s\\n" ' + shlex.quote(target_env_inline_val) + "\n"
            "    else\n"
            '      printf "\\n"\n'
            "    fi\n"
            '  elif [[ "$prop" == "EnvironmentFiles" && "$value_only" -eq 1 ]]; then\n'
            '    if [[ "$target_svc" == "' + self.fence_service + '" ]]; then\n'
            '      printf "%s\\n" ' + shlex.quote(fence_env_files_val) + "\n"
            '    elif [[ "$target_svc" == "' + self.service + '" ]]; then\n'
            '      printf "%s\\n" ' + shlex.quote(target_env_files_val) + "\n"
            "    else\n"
            '      printf "\\n"\n'
            "    fi\n"
            '  elif [[ "$value_only" -eq 1 ]]; then\n'
            '    printf "\\n"\n'
            "  else\n"
            '    echo "MainPID=' + str(pid_val) + '"\n'
            '    printf "ExecStart=%s\\n" ' + shlex.quote(exec_val) + "\n"
            '    printf "WorkingDirectory=%s\\n" ' + shlex.quote(wd_val) + "\n"
            "  fi\n"
            "  exit 0\n"
            "fi\n"
            "exit 1\n"
        )
        self.fake_systemctl.write_text(script, encoding="utf-8")
        os.chmod(str(self.fake_systemctl), 0o755)

    def default_manifest(self) -> Dict[str, Any]:
        return {
            "databases": [
                {
                    "name": "peers.db",
                    "path": str(self.peers_db),
                    "required_tables": ["peers", "messages", "tasks"],
                },
                {
                    "name": "hubbot-rust.db",
                    "path": str(self.hubbot_db),
                    "required_tables": ["hubbot_jobs"],
                },
            ],
            "files": [
                {
                    "src": str(self.src_broker),
                    "dest": str(self.dest_broker),
                    "expected_sha256": _sha256_bytes(self.v2_broker_bytes),
                    "mode": "0644",
                },
                {
                    "src": str(self.src_org),
                    "dest": str(self.dest_org),
                    "expected_sha256": _sha256_bytes(self.v2_org_bytes),
                    "mode": "0644",
                },
            ],
            "exec_check": {
                "service": self.service,
                "expected_executed_path": str(self.dest_broker),
                "expected_sha256": _sha256_bytes(self.v2_broker_bytes),
            },
            "admission_fence": {
                "mode": "quiesce_service",
                "fence_service": self.fence_service,
                "fence_health_url": self.fence_health_url,
            },
            "backup_extra_files": [str(self.extra_env), str(self.unit_file)],
            "hubbot_db_path": str(self.hubbot_db),
            "min_free_bytes": 1024,
            "health_url": self.health_url,
        }

    def write_manifest(self, data: Dict[str, Any]) -> None:
        self.manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def systemctl_invocations(self) -> List[str]:
        if not self.systemctl_log.exists():
            return []
        return [ln for ln in self.systemctl_log.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def systemctl_restart_invocations(self) -> List[str]:
        return [c for c in self.systemctl_invocations() if c.startswith("restart ")]

    def systemctl_stop_invocations(self) -> List[str]:
        return [c for c in self.systemctl_invocations() if c.startswith("stop ")]

    def systemctl_start_invocations(self) -> List[str]:
        return [c for c in self.systemctl_invocations() if c.startswith("start ")]

    def run_python_api(
        self,
        fault_hook: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        dry_run: bool = False,
        hubbot_db: Optional[str] = None,
    ) -> Tuple[int, Dict[str, Any]]:
        return DEPLOY_MOD.run_deploy(
            manifest_path=self.manifest_path,
            backup_root=self.backup_root,
            systemctl_bin=str(self.fake_systemctl),
            proc_root=self.proc_root,
            hubbot_db=hubbot_db,
            dry_run=dry_run,
            health_retries=2,
            health_retry_delay=0.05,
            fault_hook=fault_hook,
        )

    def run_cli(
        self,
        extra_args: Optional[List[str]] = None,
        env_overrides: Optional[Dict[str, str]] = None,
        use_wrapper: bool = False,
    ) -> Tuple[int, Dict[str, Any], str]:
        if use_wrapper:
            cmd = [str(WRAPPER_SCRIPT)]
        else:
            cmd = [sys.executable, str(DEPLOY_SCRIPT)]
        cmd.extend(
            [
                "--manifest",
                str(self.manifest_path),
                "--backup-root",
                str(self.backup_root),
                "--systemctl-bin",
                str(self.fake_systemctl),
                "--proc-root",
                str(self.proc_root),
            ]
        )
        if extra_args:
            cmd.extend(extra_args)

        env = os.environ.copy()
        env.pop("A1_DEPLOY_FAULT_INJECT", None)
        if use_wrapper:
            env["A1_DEPLOY_PYTHON"] = sys.executable
        if env_overrides:
            env.update(env_overrides)

        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            env=env,
            timeout=30,
        )
        report = json.loads(proc.stdout)
        return proc.returncode, report, proc.stderr

    def assert_zero_mutations(self, tc: unittest.TestCase, allow_readonly_systemctl: bool = False) -> None:
        tc.assertEqual(self.dest_broker.read_bytes(), self.v1_broker_bytes)
        tc.assertEqual(self.dest_org.read_bytes(), self.v1_org_bytes)
        tc.assertEqual(self.extra_env.read_bytes(), self.hub_env_bytes)
        tc.assertEqual(self.unit_file.read_bytes(), self.unit_file_bytes)
        tc.assertEqual(self.systemctl_restart_invocations(), [])
        if not allow_readonly_systemctl:
            tc.assertEqual(self.systemctl_invocations(), [])


class _LocalHealthServer:
    """Context manager running an ephemeral local HTTP /health server with configurable status."""

    def __init__(
        self,
        status_code: int = 200,
        body: bytes = b'{"ok":true}',
    ) -> None:
        self.status_code = status_code
        self.body = body
        self.requests_seen = 0
        self._server: Optional[http.server.ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self.url = ""

    def __enter__(self) -> "_LocalHealthServer":
        srv_ref = self

        class _PerServerHealthHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/health":
                    srv_ref.requests_seen += 1
                    self.send_response(srv_ref.status_code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(srv_ref.body)))
                    self.end_headers()
                    self.wfile.write(srv_ref.body)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PerServerHealthHandler)
        port = self._server.server_address[1]
        self.url = "http://127.0.0.1:" + str(port) + "/health"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()


class TestA1DeployGuard(unittest.TestCase):
    def test_1_fault_manifest_sha_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            manifest = env.default_manifest()
            manifest["files"][1]["expected_sha256"] = "0" * 64
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 10)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "validate_manifest")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertTrue(report["db_auto_restore_forbidden"])
            env.assert_zero_mutations(self)

    def test_2_fault_exec_target_missing_from_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Classic drift bug: manifest updates broker.remote-hub.ts while systemd runs broker.ts!
            dest_remote = env.app_dir / "broker.remote-hub.ts"
            dest_remote.write_bytes(b"// remote hub v1\n")
            manifest = env.default_manifest()
            manifest["files"] = [
                {
                    "src": str(env.src_broker),
                    "dest": str(dest_remote),
                    "expected_sha256": _sha256_bytes(env.v2_broker_bytes),
                },
                {
                    "src": str(env.src_org),
                    "dest": str(env.dest_org),
                    "expected_sha256": _sha256_bytes(env.v2_org_bytes),
                },
            ]
            # exec_check still requires broker.ts and does NOT declare unchanged_entrypoint_sha256
            manifest["exec_check"]["expected_executed_path"] = str(env.dest_broker)
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 10)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "validate_manifest")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(dest_remote.read_bytes(), b"// remote hub v1\n")
            env.assert_zero_mutations(self)

    def test_3_fault_inflight_hubbot_job_active(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            conn = sqlite3.connect(str(env.hubbot_db))
            conn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('active-job', 'running')")
            conn.commit()
            conn.close()

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 20)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(len(report["details"]["in_flight_jobs"]), 1)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_4_fault_backup_write_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            ext_lock = Path(td) / "external-deploy.lock"
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                # Root bypasses 0555 dir permissions; replace backup_root with a regular file so mkdir fails
                env.backup_root.rmdir()
                env.backup_root.write_text("not-a-directory", encoding="utf-8")
                restore_chmod = False
            else:
                os.chmod(str(env.backup_root), 0o555)
                restore_chmod = True

            try:
                rc, report, _ = env.run_cli(extra_args=["--lock-file", str(ext_lock)])
                self.assertEqual(rc, 30)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "backup_and_verify")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)
            finally:
                if restore_chmod:
                    os.chmod(str(env.backup_root), 0o700)

    def test_5a_fault_corrupt_sqlite_db_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Overwrite peers.db with corrupt non-SQLite bytes -> caught in Stage 2 live DB check
            env.peers_db.write_bytes(b"CORRUPT_DATABASE_BYTES_NOT_SQLITE" * 64)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 20)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_5b_fault_live_sqlite_db_missing_required_table(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            manifest = env.default_manifest()
            manifest["databases"][0]["required_tables"] = ["peers", "messages", "missing_critical_table"]
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 20)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["details"]["missing_table"], "missing_critical_table")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_5c_fault_restore_open_missing_required_table_in_backup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Live DB has `tasks`, but inject dropping `tasks` from backup snapshot before restore-open
            rc, report, _ = env.run_cli(
                env_overrides={"A1_DEPLOY_FAULT_INJECT": "drop_table_before_restore_open:peers.db:tasks"}
            )
            self.assertEqual(rc, 31)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "restore_open")
            self.assertEqual(report["details"]["missing_table"], "tasks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_6_fault_injected_restore_open_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))

            rc, report, _ = env.run_cli(
                env_overrides={"A1_DEPLOY_FAULT_INJECT": "corrupt_backup_before_restore_open"}
            )
            self.assertEqual(rc, 31)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "restore_open")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_7_fault_wrapper_bash_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Trigger Stage 2 failure via active hubbot job
            conn = sqlite3.connect(str(env.hubbot_db))
            conn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('queued-job', 'queued')")
            conn.commit()
            conn.close()

            sentinel = Path(td) / "must_not_exist.sentinel"
            bash_script = (
                "set -euo pipefail\n"
                'A1_DEPLOY_PYTHON="' + sys.executable + '" '
                '"' + str(WRAPPER_SCRIPT) + '" '
                '--manifest "' + str(env.manifest_path) + '" '
                '--backup-root "' + str(env.backup_root) + '" '
                '--systemctl-bin "' + str(env.fake_systemctl) + '" '
                '--proc-root "' + str(env.proc_root) + '"\n'
                'touch "' + str(sentinel) + '"\n'
            )
            proc = subprocess.run(
                ["bash", "-c", bash_script],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 20)
            self.assertFalse(sentinel.exists())
            report = json.loads(proc.stdout)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_8_fault_insufficient_disk_space(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            manifest = env.default_manifest()
            manifest["min_free_bytes"] = 10 ** 18
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 20)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

    def test_9_dry_run_verifies_backup_without_applying_or_restarting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            rc, report, _ = env.run_cli(extra_args=["--dry-run"])
            self.assertEqual(rc, 0)
            self.assertTrue(report["ok"])
            self.assertTrue(report["dry_run"])
            self.assertEqual(report["profile"], "a1")
            self.assertTrue(report["db_auto_restore_forbidden"])
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(
                report["completed_stages"],
                ["validate_manifest", "preflight_checks", "backup_and_verify"],
            )
            self.assertTrue(Path(report["backup_manifest_path"]).is_file())
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_10_happy_path_end_to_end(self) -> None:
        with _LocalHealthServer() as health_srv:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)

                rc, report, _ = env.run_cli(
                    extra_args=["--health-retries", "2"],
                    use_wrapper=True,
                )
                self.assertEqual(rc, 0)
                self.assertTrue(report["ok"])
                self.assertFalse(report["dry_run"])
                self.assertEqual(report["profile"], "a1")
                self.assertTrue(report["db_auto_restore_forbidden"])
                self.assertEqual(report["files_replaced"], 2)
                self.assertEqual(report["files_rolled_back"], 0)
                self.assertEqual(report["restarts_invoked"], 1)
                self.assertEqual(
                    report["completed_stages"],
                    [
                        "validate_manifest",
                        "preflight_checks",
                        "backup_and_verify",
                        "apply_files",
                        "restart_service",
                        "post_verify",
                    ],
                )

                # Verify backup directory permissions (0o700) and backup-manifest.json
                backup_dir = Path(report["backup_dir"])
                self.assertEqual(stat.S_IMODE(backup_dir.stat().st_mode), 0o700)
                self.assertTrue((backup_dir / "code-pre-deploy").is_dir())
                backup_manifest_path = Path(report["backup_manifest_path"])
                self.assertTrue(backup_manifest_path.is_file())
                b_manifest = json.loads(backup_manifest_path.read_text(encoding="utf-8"))
                self.assertEqual(b_manifest["schema_version"], 1)
                self.assertTrue(b_manifest["db_auto_restore_forbidden"])
                self.assertEqual(len(b_manifest["databases"]), 2)

                db_by_name = {d["name"]: d for d in b_manifest["databases"]}
                self.assertTrue(db_by_name["peers.db"]["restore_open_ok"])
                self.assertEqual(db_by_name["peers.db"]["integrity_check"], "ok")
                self.assertEqual(
                    db_by_name["peers.db"]["required_tables_counts"],
                    {"peers": 1, "messages": 2, "tasks": 1},
                )
                self.assertEqual(
                    db_by_name["peers.db"]["sha256"],
                    _sha256_path(Path(db_by_name["peers.db"]["backup_path"])),
                )
                self.assertTrue(db_by_name["hubbot-rust.db"]["restore_open_ok"])
                self.assertEqual(db_by_name["hubbot-rust.db"]["required_tables_counts"], {"hubbot_jobs": 2})

                # Verify pre-deploy files backed up with exact pre-deploy SHA-256
                backed_files = {f["source_path"]: f for f in b_manifest["files"]}
                self.assertEqual(
                    backed_files[str(env.dest_broker.resolve())]["sha256"],
                    _sha256_bytes(env.v1_broker_bytes),
                )
                self.assertEqual(
                    backed_files[str(env.dest_org.resolve())]["sha256"],
                    _sha256_bytes(env.v1_org_bytes),
                )
                self.assertEqual(
                    backed_files[str(env.extra_env.resolve())]["sha256"],
                    _sha256_bytes(env.hub_env_bytes),
                )
                self.assertEqual(
                    backed_files[str(env.unit_file.resolve())]["sha256"],
                    _sha256_bytes(env.unit_file_bytes),
                )

                # Verify code-pre-deploy copies contain exact original v1 bytes
                for applied_entry in report["applied_files"]:
                    snap_path = Path(applied_entry["pre_deploy_backup_path"])
                    self.assertTrue(snap_path.is_file())

                # Verify destination files replaced atomically with v2 bytes
                self.assertEqual(env.dest_broker.read_bytes(), env.v2_broker_bytes)
                self.assertEqual(env.dest_org.read_bytes(), env.v2_org_bytes)

                # Verify systemctl restart invoked EXACTLY ONCE
                self.assertEqual(env.systemctl_restart_invocations(), ["restart " + env.service])

                # Verify post_verify executed path, SHA-256, health HTTP 200, and live DB quick_check
                pv = report["post_verify"]
                self.assertEqual(pv["actual_executed_path"], os.path.realpath(str(env.dest_broker)))
                self.assertEqual(pv["actual_executed_sha256"], _sha256_bytes(env.v2_broker_bytes))
                self.assertEqual(pv["health"]["status"], 200)
                self.assertEqual([d["quick_check"] for d in pv["db_quick_checks"]], ["ok", "ok"])
                self.assertEqual(report["fence_initial_state"], "active")
                self.assertTrue(report["fence_recovery_ok"])
                self.assertTrue(report["fence_readiness_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertFalse(report["manual_action_required"])

    def test_11_post_verify_catches_proc_executing_wrong_script_after_restart(self) -> None:
        with _LocalHealthServer() as health_srv:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                wrong_script = env.app_dir / "broker.remote-hub.ts"
                wrong_script.write_bytes(b"// stale script\n")
                # Pre-deploy /proc matches broker.ts, but after restart process runs broker.remote-hub.ts
                env.set_fake_systemctl(on_restart_switch_proc_script="broker.remote-hub.ts")

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 60)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "post_verify")
                self.assertEqual(
                    report["details"]["actual_executed_path"],
                    os.path.realpath(str(wrong_script)),
                )

    def test_12_python39_ast_and_tokenize_compatibility(self) -> None:
        py_files = [
            DEPLOY_SCRIPT,
            REPO_ROOT / "tests" / "test_a1_deploy_guard.py",
            REPO_ROOT / "tests" / "test_a1_deploy_guard_real_process.py",
        ]
        for py_path in py_files:
            with self.subTest(file=py_path.name):
                source = py_path.read_text(encoding="utf-8")

                # 1. Must parse cleanly with Python 3.9 grammar
                tree = ast.parse(source, filename=str(py_path), feature_version=(3, 9))

                # 2. Must NOT use `from __future__ import annotations`
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                        imported = [alias.name for alias in node.names]
                        self.assertNotIn(
                            "annotations",
                            imported,
                            "from __future__ import annotations is forbidden for strict Python 3.9 compatibility",
                        )

                # 3. Must NOT use PEP 604 `X | Y` BitOr inside any type annotation
                def _assert_no_bitor_annotation(ann_node: Optional[ast.AST], ctx: str) -> None:
                    if ann_node is None:
                        return
                    for sub in ast.walk(ann_node):
                        if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr):
                            self.fail("PEP 604 BitOr union found in annotation (" + ctx + ")")

                for node in ast.walk(tree):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        _assert_no_bitor_annotation(node.returns, "return of " + node.name)
                        all_args = (
                            list(getattr(node.args, "posonlyargs", []))
                            + list(node.args.args)
                            + list(node.args.kwonlyargs)
                        )
                        if node.args.vararg is not None:
                            all_args.append(node.args.vararg)
                        if node.args.kwarg is not None:
                            all_args.append(node.args.kwarg)
                        for arg in all_args:
                            _assert_no_bitor_annotation(arg.annotation, node.name + "." + arg.arg)
                    elif isinstance(node, ast.AnnAssign):
                        _assert_no_bitor_annotation(node.annotation, "AnnAssign line " + str(node.lineno))

                # 4. Must NOT contain backslashes inside f-string expressions (PEP 701 / 3.12+ only)
                lines = source.splitlines(keepends=True)

                def _slice_node(n: ast.AST) -> str:
                    seg = ast.get_source_segment(source, n)
                    if seg is not None:
                        return seg
                    lineno = getattr(n, "lineno", 1) - 1
                    end_lineno = getattr(n, "end_lineno", lineno + 1) - 1
                    col = getattr(n, "col_offset", 0)
                    end_col = getattr(n, "end_col_offset", None)
                    if lineno == end_lineno:
                        return lines[lineno][col:end_col]
                    parts = [lines[lineno][col:]]
                    parts.extend(lines[lineno + 1 : end_lineno])
                    parts.append(lines[end_lineno][:end_col])
                    return "".join(parts)

                for node in ast.walk(tree):
                    if isinstance(node, ast.JoinedStr):
                        for val in node.values:
                            if isinstance(val, ast.FormattedValue):
                                expr_src = _slice_node(val)
                                self.assertNotIn(
                                    "\\",
                                    expr_src,
                                    "Backslash inside f-string expression forbidden in Python 3.9: " + expr_src,
                                )

                # 5. Tokenize verification (also rejects datetime.UTC which is Python 3.11+)
                tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
                self.assertGreater(len(tokens), 0)
                for idx in range(len(tokens) - 2):
                    if (
                        tokens[idx].type == tokenize.NAME
                        and tokens[idx].string == "datetime"
                        and tokens[idx + 1].string == "."
                        and tokens[idx + 2].type == tokenize.NAME
                        and tokens[idx + 2].string == "UTC"
                    ):
                        self.fail("datetime.UTC is Python 3.11+ only; use datetime.timezone.utc")

    def test_13_fault_empty_databases_list(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            manifest = env.default_manifest()
            manifest["databases"] = []
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 10)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "validate_manifest")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

    def test_14_fault_missing_second_required_db(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Only peers.db included, hubbot-rust.db omitted -> must fail closed!
            manifest = env.default_manifest()
            manifest["databases"] = [manifest["databases"][0]]
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 10)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "validate_manifest")
            self.assertIn("hubbot-rust.db", report["details"]["missing_required_dbs"])
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

            # Empty required_db_names override -> must ALSO fail closed!
            manifest_empty_req = env.default_manifest()
            manifest_empty_req["required_db_names"] = []
            env.write_manifest(manifest_empty_req)

            rc2, report2, _ = env.run_cli()
            self.assertEqual(rc2, 10)
            self.assertFalse(report2["ok"])
            self.assertEqual(report2["failed_stage"], "validate_manifest")
            self.assertEqual(report2["files_replaced"], 0)
            self.assertEqual(report2["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

    def test_15_fault_missing_or_empty_required_tables(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Case A: omitted required_tables
            manifest = env.default_manifest()
            del manifest["databases"][0]["required_tables"]
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 10)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "validate_manifest")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

            # Case B: empty required_tables: []
            manifest_empty = env.default_manifest()
            manifest_empty["databases"][1]["required_tables"] = []
            env.write_manifest(manifest_empty)

            rc2, report2, _ = env.run_cli()
            self.assertEqual(rc2, 10)
            self.assertFalse(report2["ok"])
            self.assertEqual(report2["failed_stage"], "validate_manifest")
            self.assertEqual(report2["files_replaced"], 0)
            self.assertEqual(report2["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

    def test_16_fault_omitted_health_url(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Case A: omitted
            manifest = env.default_manifest()
            del manifest["health_url"]
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 10)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "validate_manifest")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

            # Case B: empty string
            manifest_empty = env.default_manifest()
            manifest_empty["health_url"] = "   "
            env.write_manifest(manifest_empty)

            rc2, report2, _ = env.run_cli()
            self.assertEqual(rc2, 10)
            self.assertFalse(report2["ok"])
            self.assertEqual(report2["failed_stage"], "validate_manifest")
            self.assertEqual(report2["files_replaced"], 0)
            self.assertEqual(report2["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

    def test_17_fault_omitted_or_nonpositive_min_free_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            for bad_case in ("omit", 0, -512):
                manifest = env.default_manifest()
                if bad_case == "omit":
                    del manifest["min_free_bytes"]
                else:
                    manifest["min_free_bytes"] = bad_case
                env.write_manifest(manifest)

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 10, "Expected exit 10 for min_free_bytes=" + str(bad_case))
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "validate_manifest")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                env.assert_zero_mutations(self)

    def test_18_fault_omitted_or_empty_backup_extra_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            for bad_case in ("omit", []):
                manifest = env.default_manifest()
                if bad_case == "omit":
                    del manifest["backup_extra_files"]
                else:
                    manifest["backup_extra_files"] = []
                env.write_manifest(manifest)

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 10, "Expected exit 10 for backup_extra_files=" + str(bad_case))
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "validate_manifest")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                env.assert_zero_mutations(self)

    def test_19_fault_predeploy_systemd_execstart_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Service ExecStart runs broker.ts, but manifest tries to deploy broker.remote-hub.ts
            dest_remote = env.app_dir / "broker.remote-hub.ts"
            dest_remote.write_bytes(b"// remote hub v1\n")
            manifest = env.default_manifest()
            manifest["files"] = [
                {
                    "src": str(env.src_broker),
                    "dest": str(dest_remote),
                    "expected_sha256": _sha256_bytes(env.v2_broker_bytes),
                    "mode": "0644",
                },
            ]
            manifest["exec_check"] = {
                "service": env.service,
                "expected_executed_path": str(dest_remote),
                "expected_sha256": _sha256_bytes(env.v2_broker_bytes),
            }
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 20)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(
                report["details"]["actual_systemd_executed_path"],
                os.path.realpath(str(env.dest_broker)),
            )
            self.assertEqual(
                report["details"]["expected_executed_path"],
                os.path.realpath(str(dest_remote)),
            )
            self.assertEqual(dest_remote.read_bytes(), b"// remote hub v1\n")
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_20_fault_predeploy_active_proc_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            wrong_script = env.app_dir / "broker.remote-hub.ts"
            wrong_script.write_bytes(b"// stale active script\n")
            # Systemd ExecStart says broker.ts, but currently running /proc/<MainPID> executes broker.remote-hub.ts
            env.set_proc_cmdline([b"/usr/local/bin/bun", b"run", b"broker.remote-hub.ts"], env.app_dir)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 20)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "preflight_checks")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(
                report["details"]["actual_proc_executed_path"],
                os.path.realpath(str(wrong_script)),
            )
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_21_auxiliary_module_deploy_requires_verified_unchanged_entrypoint_sha256(self) -> None:
        with _LocalHealthServer() as health_srv:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                v1_broker_sha = _sha256_bytes(env.v1_broker_bytes)

                # Case A: mismatched unchanged_entrypoint_sha256 -> fail closed rc=10
                manifest_bad = env.default_manifest()
                manifest_bad["files"] = [manifest_bad["files"][1]]  # only org_corrections.ts
                manifest_bad["exec_check"] = {
                    "service": env.service,
                    "expected_executed_path": str(env.dest_broker),
                    "expected_sha256": "f" * 64,
                    "unchanged_entrypoint_sha256": "f" * 64,
                }
                env.write_manifest(manifest_bad)
                rc_bad, report_bad, _ = env.run_cli()
                self.assertEqual(rc_bad, 10)
                self.assertFalse(report_bad["ok"])
                self.assertEqual(report_bad["failed_stage"], "validate_manifest")
                self.assertEqual(report_bad["files_replaced"], 0)
                self.assertEqual(report_bad["restarts_invoked"], 0)
                env.assert_zero_mutations(self)

                # Case B: exact on-disk unchanged_entrypoint_sha256 matching systemd ExecStart -> succeeds cleanly
                manifest_ok = env.default_manifest()
                manifest_ok["files"] = [manifest_ok["files"][1]]  # only org_corrections.ts
                manifest_ok["exec_check"] = {
                    "service": env.service,
                    "expected_executed_path": str(env.dest_broker),
                    "expected_sha256": v1_broker_sha,
                    "unchanged_entrypoint_sha256": v1_broker_sha,
                }
                env.write_manifest(manifest_ok)
                rc_ok, report_ok, _ = env.run_cli()
                self.assertEqual(rc_ok, 0)
                self.assertTrue(report_ok["ok"])
                self.assertEqual(report_ok["files_replaced"], 1)
                self.assertEqual(report_ok["restarts_invoked"], 1)
                self.assertEqual(env.dest_broker.read_bytes(), env.v1_broker_bytes)
                self.assertEqual(env.dest_org.read_bytes(), env.v2_org_bytes)

    def test_22_fault_concurrent_flock_contention(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            lock_path = env.backup_root / ".a1-safe-deploy.lock"
            lock_fh = lock_path.open("a+", encoding="utf-8")
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 11)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "acquire_lock")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertTrue(report["db_auto_restore_forbidden"])
                env.assert_zero_mutations(self)
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                lock_fh.close()

    def test_23_fault_mid_multifile_swap_failure_rolls_back_code_only_never_touches_dbs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))

            # Record exact pre-deploy DB mtime_ns + SHA-256 to prove ZERO DB touches or auto-restore
            peers_db_stat_before = env.peers_db.stat()
            peers_db_sha_before = _sha256_path(env.peers_db)
            hubbot_db_stat_before = env.hubbot_db.stat()
            hubbot_db_sha_before = _sha256_path(env.hubbot_db)

            # Inject OSError when replacing file index 1 (org_corrections.ts) AFTER file index 0 (broker.ts) succeeded
            rc, report, _ = env.run_cli(
                env_overrides={"A1_DEPLOY_FAULT_INJECT": "fail_apply_replace_index:1"}
            )
            self.assertEqual(rc, 40)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "apply_files")
            self.assertTrue(report["db_auto_restore_forbidden"])
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(report["files_replaced"], 1)
            self.assertEqual(report["files_rolled_back"], 1)
            self.assertEqual(env.systemctl_restart_invocations(), [])

            details = report["details"]
            self.assertEqual(details["failed_index"], 1)
            self.assertEqual(details["failed_dest"], os.path.realpath(str(env.dest_org)))
            self.assertTrue(details["rollback_succeeded"])
            self.assertEqual(details["rollback_errors"], [])
            self.assertTrue(details["db_auto_restore_forbidden"])
            self.assertEqual(details["databases_touched"], [])
            self.assertEqual(len(details["rolled_back_files"]), 1)
            self.assertEqual(
                details["rolled_back_files"][0]["dest"],
                os.path.realpath(str(env.dest_broker)),
            )
            self.assertEqual(
                details["rolled_back_files"][0]["restored_sha256"],
                _sha256_bytes(env.v1_broker_bytes),
            )

            # File 0 (broker.ts) MUST be restored to exact original v1 bytes AND original mode (0o640)
            self.assertEqual(env.dest_broker.read_bytes(), env.v1_broker_bytes)
            self.assertEqual(stat.S_IMODE(env.dest_broker.stat().st_mode), 0o640)
            # File 1 (org_corrections.ts) MUST still have original v1 bytes
            self.assertEqual(env.dest_org.read_bytes(), env.v1_org_bytes)

            # No leftover staging temp files in app_dir
            leftover_tmps = [
                p.name for p in env.app_dir.iterdir() if p.name.startswith(".a1deploy.") or p.name.startswith(".a1rollback.")
            ]
            self.assertEqual(leftover_tmps, [])

            # Production SQLite databases MUST be completely untouched (exact same mtime_ns + sha256)
            self.assertEqual(env.peers_db.stat().st_mtime_ns, peers_db_stat_before.st_mtime_ns)
            self.assertEqual(_sha256_path(env.peers_db), peers_db_sha_before)
            self.assertEqual(env.hubbot_db.stat().st_mtime_ns, hubbot_db_stat_before.st_mtime_ns)
            self.assertEqual(_sha256_path(env.hubbot_db), hubbot_db_sha_before)

    def test_24_cli_help_documents_hardened_invariants(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(DEPLOY_SCRIPT), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0)
        normalized = " ".join(proc.stdout.split())
        self.assertIn("db_auto_restore_forbidden=true", normalized)
        self.assertIn("--lock-file", normalized)
        self.assertIn("--profile", normalized)
        self.assertIn("BEGIN IMMEDIATE", normalized)
        self.assertIn("canonical", normalized)

    def test_25_regression_maradot_bypass1_toctou_before_restore_open_delete_and_wal(self) -> None:
        """Exact Maradot Bypass #1: before_restore_open tries to INSERT running job into live hubbot-rust.db.

        Must fail closed in BOTH DELETE and WAL modes:
        - BEGIN IMMEDIATE blocks concurrent writer with OperationalError (database is locked)
        - deploy exits nonzero, files_replaced == 0, restarts == 0
        - live hubbot-rust.db SHA-256, mtime_ns, and row count completely unchanged (0 corruption)
        - fence_service cleanly restarted in finally:
        """
        for jmode in ("DELETE", "WAL"):
            with self.subTest(journal_mode=jmode):
                with _LocalHealthServer() as health_srv:
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(
                            Path(td), health_url=health_srv.url, journal_mode=jmode
                        )
                        hubbot_sha_before = _sha256_path(env.hubbot_db)
                        hubbot_mtime_before = env.hubbot_db.stat().st_mtime_ns
                        peers_sha_before = _sha256_path(env.peers_db)

                        caught_errors: List[Exception] = []

                        def maradot_toctou_hook(event: str, ctx: Dict[str, Any]) -> None:
                            if event == "before_restore_open" and ctx.get("db_name") == "hubbot-rust.db":
                                wconn = sqlite3.connect(str(env.hubbot_db), timeout=0.1)
                                try:
                                    wconn.execute(
                                        "INSERT INTO hubbot_jobs (title, status) VALUES ('maradot-race', 'running')"
                                    )
                                    wconn.commit()
                                except sqlite3.OperationalError as exc:
                                    caught_errors.append(exc)
                                    raise
                                finally:
                                    wconn.close()

                        rc, report = env.run_python_api(fault_hook=maradot_toctou_hook)

                        # 1. BEGIN IMMEDIATE MUST have blocked the concurrent writer with database is locked
                        self.assertEqual(len(caught_errors), 1)
                        self.assertIsInstance(caught_errors[0], sqlite3.OperationalError)
                        self.assertIn("locked", str(caught_errors[0]).lower())

                        # 2. Deploy MUST exit nonzero with 0 files replaced and 0 target restarts
                        self.assertNotEqual(rc, 0)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

                        # 3. Live hubbot-rust.db MUST be byte-for-byte unchanged with 0 corruption
                        self.assertEqual(_sha256_path(env.hubbot_db), hubbot_sha_before)
                        self.assertEqual(env.hubbot_db.stat().st_mtime_ns, hubbot_mtime_before)
                        self.assertEqual(_sha256_path(env.peers_db), peers_sha_before)
                        chk = sqlite3.connect(str(env.hubbot_db))
                        try:
                            self.assertEqual(
                                [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                                ["ok"],
                            )
                            rows = chk.execute("SELECT title, status FROM hubbot_jobs").fetchall()
                            self.assertEqual(len(rows), 2)
                            self.assertNotIn(("maradot-race", "running"), rows)
                        finally:
                            chk.close()

                        # 4. fence_service MUST be cleanly restarted in finally:
                        self.assertEqual(env.service_state(env.fence_service), "active")
                        self.assertIn("stop " + env.fence_service, env.systemctl_stop_invocations())
                        self.assertIn("start " + env.fence_service, env.systemctl_start_invocations())
                        self.assertTrue(report["admission_fence"]["fence_service_restarted_by_deploy"])
                        self.assertTrue(report["admission_fence"]["db_lock_released"])

    def test_26_regression_prefence_race_during_systemctl_stop_delete_and_wal(self) -> None:
        """Pre-fence race: running job commits right after Stage 2 pre-check while fence_service is stopping.

        Post-stop check INSIDE BEGIN IMMEDIATE MUST catch active_jobs == 1, exit nonzero,
        files_replaced == 0, restarts == 0 on target service, live DB untouched (running row preserved),
        and fence_service cleanly restarted in finally: (tested in BOTH DELETE and WAL modes).
        """
        for jmode in ("DELETE", "WAL"):
            with self.subTest(journal_mode=jmode, variant="python_hook"):
                with _LocalHealthServer() as health_srv:
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(
                            Path(td), health_url=health_srv.url, journal_mode=jmode
                        )

                        def prefence_commit_hook(event: str, ctx: Dict[str, Any]) -> None:
                            if event == "before_fence_acquire":
                                wconn = sqlite3.connect(str(env.hubbot_db), timeout=5.0)
                                try:
                                    wconn.execute(
                                        "INSERT INTO hubbot_jobs (title, status) VALUES ('stop-window-race', 'running')"
                                    )
                                    wconn.commit()
                                finally:
                                    wconn.close()

                        rc, report = env.run_python_api(fault_hook=prefence_commit_hook)
                        self.assertEqual(rc, 21)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "admission_fence")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(len(report["details"]["in_flight_jobs"]), 1)
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

                        # Live DB preserved intact (committed running job row still present, integrity ok)
                        chk = sqlite3.connect(str(env.hubbot_db))
                        try:
                            self.assertEqual(
                                [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                                ["ok"],
                            )
                            running_rows = chk.execute(
                                "SELECT title FROM hubbot_jobs WHERE status = 'running'"
                            ).fetchall()
                            self.assertEqual(running_rows, [("stop-window-race",)])
                        finally:
                            chk.close()

                        # fence_service restarted cleanly in finally:
                        self.assertEqual(env.service_state(env.fence_service), "active")
                        self.assertTrue(report["admission_fence"]["fence_service_restarted_by_deploy"])
                        self.assertTrue(report["fence_readiness_ok"])
                        self.assertTrue(report["admission_fence"]["db_lock_released"])

            with self.subTest(journal_mode=jmode, variant="cli_during_systemctl_stop"):
                with _LocalHealthServer() as health_srv:
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(
                            Path(td), health_url=health_srv.url, journal_mode=jmode
                        )
                        insert_cmd = (
                            sys.executable
                            + ' -c "import sqlite3; c=sqlite3.connect(\''
                            + str(env.hubbot_db)
                            + "'); c.execute(\\\"INSERT INTO hubbot_jobs (title, status) "
                            + "VALUES ('stop-cli-race', 'claimed')\\\"); c.commit(); c.close()\""
                        )
                        env.set_fake_systemctl(on_stop_shell=insert_cmd)

                        rc, report, _ = env.run_cli()
                        self.assertEqual(rc, 21)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "admission_fence")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(len(report["details"]["in_flight_jobs"]), 1)
                        self.assertEqual(report["details"]["in_flight_jobs"][0]["status"], "claimed")
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)
                        self.assertEqual(env.service_state(env.fence_service), "active")
                        self.assertTrue(report["admission_fence"]["fence_service_restarted_by_deploy"])
                        self.assertTrue(report["fence_readiness_ok"])

    def test_27_regression_maradot_bypass2_hubbot_db_path_override_mismatch(self) -> None:
        """Exact Maradot Bypass #2: real hubbot-rust.db has running job, empty fake DB passed as hubbot_db_path.

        Must fail closed immediately in Stage 1 (canonical identity mismatch) for BOTH manifest override
        and CLI --hubbot-db override, AND defense-in-depth must scan every DB in databases[].
        """
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Insert real active running job into backed-up hubbot-rust.db
            conn = sqlite3.connect(str(env.hubbot_db))
            conn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('real-active-job', 'running')")
            conn.commit()
            conn.close()
            real_hubbot_sha_before = _sha256_path(env.hubbot_db)

            # Create separate empty decoy DB with an empty hubbot_jobs table
            decoy_db = env.db_dir / "decoy-empty-hubbot.db"
            dconn = sqlite3.connect(str(decoy_db))
            dconn.execute(
                "CREATE TABLE hubbot_jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, status TEXT NOT NULL)"
            )
            dconn.commit()
            dconn.close()

            # Case A: manifest.hubbot_db_path override points to decoy DB -> FAIL CLOSED Stage 1
            manifest_override = env.default_manifest()
            manifest_override["hubbot_db_path"] = str(decoy_db)
            env.write_manifest(manifest_override)

            rc_a, report_a, _ = env.run_cli()
            self.assertEqual(rc_a, 10)
            self.assertFalse(report_a["ok"])
            self.assertEqual(report_a["failed_stage"], "validate_manifest")
            self.assertEqual(report_a["files_replaced"], 0)
            self.assertEqual(report_a["restarts_invoked"], 0)
            self.assertEqual(_sha256_path(env.hubbot_db), real_hubbot_sha_before)
            env.assert_zero_mutations(self)

            # Case B: CLI --hubbot-db override points to decoy DB (even with valid manifest) -> FAIL CLOSED Stage 1
            env.write_manifest(env.default_manifest())
            rc_b, report_b, _ = env.run_cli(extra_args=["--hubbot-db", str(decoy_db)])
            self.assertEqual(rc_b, 10)
            self.assertFalse(report_b["ok"])
            self.assertEqual(report_b["failed_stage"], "validate_manifest")
            self.assertEqual(report_b["files_replaced"], 0)
            self.assertEqual(report_b["restarts_invoked"], 0)
            self.assertEqual(_sha256_path(env.hubbot_db), real_hubbot_sha_before)
            env.assert_zero_mutations(self)

            # Case C (defense-in-depth): real hubbot-rust.db is idle, but another DB in databases[] has running hubbot_jobs
            conn2 = sqlite3.connect(str(env.hubbot_db))
            conn2.execute("UPDATE hubbot_jobs SET status = 'completed' WHERE status = 'running'")
            conn2.commit()
            conn2.close()
            shadow_db = env.db_dir / "shadow.db"
            sconn = sqlite3.connect(str(shadow_db))
            sconn.execute("CREATE TABLE hubbot_jobs (id INTEGER PRIMARY KEY, title TEXT, status TEXT)")
            sconn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('shadow-active', 'running')")
            sconn.commit()
            sconn.close()
            manifest_shadow = env.default_manifest()
            manifest_shadow["databases"].append(
                {
                    "name": "shadow.db",
                    "path": str(shadow_db),
                    "required_tables": ["hubbot_jobs"],
                }
            )
            env.write_manifest(manifest_shadow)
            rc_c, report_c, _ = env.run_cli()
            self.assertEqual(rc_c, 20)
            self.assertFalse(report_c["ok"])
            self.assertEqual(report_c["failed_stage"], "preflight_checks")
            self.assertEqual(report_c["files_replaced"], 0)
            self.assertEqual(report_c["restarts_invoked"], 0)
            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_28_canonical_identity_symlink_hardlink_and_environment_file(self) -> None:
        """Verify symlink matching same canonical identity succeeds, while hardlink & EnvironmentFile mismatch fail closed."""
        with _LocalHealthServer() as health_srv:
            # Case A: symlink pointing to exact canonical hubbot-rust.db in BOTH hubbot_db_path & EnvironmentFile -> PASSES
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                symlink_db = env.db_dir / "hubbot-current.db"
                os.symlink(str(env.hubbot_db), str(symlink_db))
                hubbot_env_file = env.app_dir / "hubbot.env"
                hubbot_env_file.write_text(
                    'HUBBOT_DB_PATH="' + str(symlink_db) + '"\n',
                    encoding="utf-8",
                )
                env.set_fake_systemctl(fence_environment_file=str(hubbot_env_file))

                manifest = env.default_manifest()
                manifest["hubbot_db_path"] = str(symlink_db)
                manifest["admission_fence"]["expected_live_hubbot_db_path"] = str(symlink_db)
                env.write_manifest(manifest)

                rc_ok, report_ok, _ = env.run_cli()
                self.assertEqual(rc_ok, 0)
                self.assertTrue(report_ok["ok"])
                self.assertEqual(report_ok["files_replaced"], 2)
                self.assertEqual(report_ok["restarts_invoked"], 1)
                self.assertTrue(report_ok["preflight"]["live_service_db_check"]["environment_file_checked"])

            # Case B: EnvironmentFile HUBBOT_DB_PATH points to a DIFFERENT DB -> FAIL CLOSED Stage 2
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                other_db = env.db_dir / "other-live-hubbot.db"
                oconn = sqlite3.connect(str(other_db))
                oconn.execute("CREATE TABLE hubbot_jobs (id INTEGER PRIMARY KEY, status TEXT)")
                oconn.commit()
                oconn.close()

                bad_env_file = env.app_dir / "hubbot.env"
                bad_env_file.write_text(
                    "HUBBOT_DB_PATH=" + str(other_db) + "\n",
                    encoding="utf-8",
                )
                env.set_fake_systemctl(fence_environment_file=str(bad_env_file))

                rc_env, report_env, _ = env.run_cli()
                self.assertEqual(rc_env, 20)
                self.assertFalse(report_env["ok"])
                self.assertEqual(report_env["failed_stage"], "preflight_checks")
                self.assertEqual(report_env["files_replaced"], 0)
                self.assertEqual(report_env["restarts_invoked"], 0)
                self.assertEqual(env.systemctl_stop_invocations(), [])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

            # Case C: Hardlink at different path (same st_ino, different realpath) -> FAIL CLOSED Stage 1
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                hardlink_db = env.db_dir / "hubbot-hardlink.db"
                os.link(str(env.hubbot_db), str(hardlink_db))
                manifest = env.default_manifest()
                manifest["hubbot_db_path"] = str(hardlink_db)
                env.write_manifest(manifest)

                rc_hl, report_hl, _ = env.run_cli()
                self.assertEqual(rc_hl, 10)
                self.assertFalse(report_hl["ok"])
                self.assertEqual(report_hl["failed_stage"], "validate_manifest")
                self.assertEqual(report_hl["files_replaced"], 0)
                self.assertEqual(report_hl["restarts_invoked"], 0)
                env.assert_zero_mutations(self)

            # Case D: Mismatched admission_fence.expected_live_hubbot_db_path -> FAIL CLOSED Stage 1
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                other_db = env.db_dir / "other-live.db"
                other_db.write_bytes(b"not-the-same-db")
                manifest = env.default_manifest()
                manifest["admission_fence"]["expected_live_hubbot_db_path"] = str(other_db)
                env.write_manifest(manifest)

                rc_exp, report_exp, _ = env.run_cli()
                self.assertEqual(rc_exp, 10)
                self.assertFalse(report_exp["ok"])
                self.assertEqual(report_exp["failed_stage"], "validate_manifest")
                self.assertEqual(report_exp["files_replaced"], 0)
                self.assertEqual(report_exp["restarts_invoked"], 0)
                env.assert_zero_mutations(self)

    def test_29_fault_omitted_or_none_admission_fence_in_a1_profile(self) -> None:
        """Omitted, null, mode='none', or incomplete admission_fence MUST fail closed in Stage 1 (exit 10)."""
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            bad_cases: List[Tuple[str, Any]] = [
                ("omit", "__OMIT__"),
                ("null", None),
                ("mode_none", {"mode": "none"}),
                ("mode_unknown", {"mode": "best_effort"}),
                ("quiesce_missing_service", {"mode": "quiesce_service"}),
                ("mode_http_quiesce_rejected", {
                    "mode": "http_quiesce",
                    "pause_url": "http://127.0.0.1:9999/pause",
                    "status_url": "http://127.0.0.1:9999/status",
                    "resume_url": "http://127.0.0.1:9999/resume",
                }),
            ]
            for label, bad_fence in bad_cases:
                with self.subTest(case=label):
                    manifest = env.default_manifest()
                    if bad_fence == "__OMIT__":
                        del manifest["admission_fence"]
                    else:
                        manifest["admission_fence"] = bad_fence
                    env.write_manifest(manifest)

                    rc, report, _ = env.run_cli()
                    self.assertEqual(rc, 10)
                    self.assertFalse(report["ok"])
                    self.assertEqual(report["failed_stage"], "validate_manifest")
                    self.assertEqual(report["files_replaced"], 0)
                    self.assertEqual(report["restarts_invoked"], 0)
                    env.assert_zero_mutations(self)

    def test_30_wal_mode_live_db_happy_path_and_same_service_deploy(self) -> None:
        """WAL-mode live DBs (even with active reader + uncheckpointed WAL frames) deploy cleanly under BEGIN IMMEDIATE."""
        with _LocalHealthServer() as health_srv:
            # Case A: WAL-mode live DBs with uncheckpointed frames + target != fence_service
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url, journal_mode="WAL")
                # Hold a read-only observer open and commit a new completed row so -wal is non-empty!
                observer = sqlite3.connect(str(env.hubbot_db))
                try:
                    observer.execute("SELECT COUNT(*) FROM hubbot_jobs").fetchone()
                    writer = sqlite3.connect(str(env.hubbot_db))
                    writer.execute(
                        "INSERT INTO hubbot_jobs (title, status) VALUES ('wal-uncheckpointed', 'completed')"
                    )
                    writer.commit()
                    writer.close()

                    rc, report, _ = env.run_cli()
                    self.assertEqual(rc, 0)
                    self.assertTrue(report["ok"])
                    self.assertEqual(report["files_replaced"], 2)
                    self.assertEqual(report["restarts_invoked"], 1)
                    self.assertEqual(env.service_state(env.fence_service), "active")
                    self.assertEqual(
                        report["admission_fence"]["assertions_passed"],
                        ["post_acquire", "before_apply", "before_file_swap", "before_restart"],
                    )
                    self.assertTrue(report["admission_fence"]["fence_service_stopped_by_deploy"])
                    self.assertTrue(report["admission_fence"]["fence_service_restarted_by_deploy"])
                    self.assertTrue(report["admission_fence"]["db_lock_released"])

                    # Backup copy MUST contain all 3 rows and be in DELETE journal mode for safe mode=ro
                    b_manifest = json.loads(
                        Path(report["backup_manifest_path"]).read_text(encoding="utf-8")
                    )
                    h_bak = [d for d in b_manifest["databases"] if d["name"] == "hubbot-rust.db"][0]
                    self.assertEqual(h_bak["required_tables_counts"], {"hubbot_jobs": 3})
                    self.assertTrue(h_bak["restore_open_ok"])
                finally:
                    observer.close()

                # Live DB integrity + all 3 rows intact
                chk = sqlite3.connect(str(env.hubbot_db))
                try:
                    self.assertEqual(
                        [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()], ["ok"]
                    )
                    self.assertEqual(
                        chk.execute("SELECT COUNT(*) FROM hubbot_jobs").fetchone()[0], 3
                    )
                finally:
                    chk.close()

            # Case B: Deploying fence_service itself (target_service == fence_service; fence_health_url optional)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url, journal_mode="WAL")
                manifest = env.default_manifest()
                manifest["exec_check"]["service"] = env.fence_service
                del manifest["admission_fence"]["fence_health_url"]
                env.write_manifest(manifest)

                rc2, report2, _ = env.run_cli()
                self.assertEqual(rc2, 0)
                self.assertTrue(report2["ok"])
                self.assertEqual(report2["files_replaced"], 2)
                self.assertEqual(report2["restarts_invoked"], 1)
                self.assertTrue(report2["restart"]["same_as_fence_service"])
                self.assertEqual(report2["restart"]["action"], "start")
                self.assertEqual(env.service_state(env.fence_service), "active")
                self.assertTrue(report2["fence_readiness_ok"])
                self.assertTrue(report2["admission_fence"]["db_lock_released"])

    def test_31_http_quiesce_mode_is_rejected_fail_closed(self) -> None:
        """mode='http_quiesce' is completely removed and MUST fail closed in Stage 1 (rc=10, 0 mutations)."""
        with _LocalHealthServer() as health_srv:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                manifest = env.default_manifest()
                manifest["admission_fence"] = {
                    "mode": "http_quiesce",
                    "pause_url": "http://127.0.0.1:19991/pause",
                    "status_url": "http://127.0.0.1:19991/status",
                    "resume_url": "http://127.0.0.1:19991/resume",
                }
                env.write_manifest(manifest)

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 10)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "validate_manifest")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertEqual(report["details"]["mode"], "http_quiesce")
                self.assertEqual(report["details"]["allowed_modes"], ["quiesce_service"])
                env.assert_zero_mutations(self)

    def test_32_fence_stop_timeout_still_active_and_degraded_recovery(self) -> None:
        """Cover fence_service stop edge cases: timeout, rc=0 still-active, and stop failure leaving service down."""
        with _LocalHealthServer() as health_srv:
            # Case A: systemctl stop times out while service stays active -> rc=21, 0 mutations, exact state
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                manifest = env.default_manifest()
                manifest["admission_fence"]["stop_timeout_seconds"] = 0.3
                env.write_manifest(manifest)

                slow_stop = (
                    "#!/usr/bin/env bash\n"
                    'if [[ "${1:-}" == "stop" && "${2:-}" == "' + env.fence_service + '" ]]; then\n'
                    "  sleep 3\n"
                    "  exit 0\n"
                    "fi\n"
                    'exec "' + str(env.fake_systemctl) + '" "$@"\n'
                )
                wrap_ctl = Path(td) / "bin" / "slow_stop_systemctl"
                wrap_ctl.write_text(slow_stop, encoding="utf-8")
                os.chmod(str(wrap_ctl), 0o755)
                env.fake_systemctl = wrap_ctl

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 21)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "admission_fence")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertTrue(bool(report["fence_stop_error"]))
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertFalse(report["fence_recovery_attempted"])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

            # Case B: systemctl stop returns 0, but is-active STILL reports active -> rc=21, 0 mutations
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                orig_ctl = Path(td) / "bin" / "orig_systemctl"
                env.fake_systemctl.rename(orig_ctl)
                still_active_ctl = (
                    "#!/usr/bin/env bash\n"
                    'if [[ "${1:-}" == "stop" && "${2:-}" == "' + env.fence_service + '" ]]; then\n'
                    "  exit 0\n"
                    "fi\n"
                    'exec "' + str(orig_ctl) + '" "$@"\n'
                )
                env.fake_systemctl.write_text(still_active_ctl, encoding="utf-8")
                os.chmod(str(env.fake_systemctl), 0o755)

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 21)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "admission_fence")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertIn("STILL active", str(report["fence_stop_error"]))
                self.assertEqual(report["fence_service_final_state"], "active")
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

            # Case C: systemctl stop fails (rc=1) AND leaves service failed -> cleanup attempts recovery!
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                orig_ctl = Path(td) / "bin" / "orig_systemctl"
                env.fake_systemctl.rename(orig_ctl)
                degraded_stop_ctl = (
                    "#!/usr/bin/env bash\n"
                    'if [[ "${1:-}" == "stop" && "${2:-}" == "' + env.fence_service + '" ]]; then\n'
                    '  echo "failed" > "' + str(env.systemd_state_dir / (env.fence_service + ".state")) + '"\n'
                    '  echo "unit entered failed state" >&2\n'
                    "  exit 1\n"
                    "fi\n"
                    'exec "' + str(orig_ctl) + '" "$@"\n'
                )
                env.fake_systemctl.write_text(degraded_stop_ctl, encoding="utf-8")
                os.chmod(str(env.fake_systemctl), 0o755)

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 21)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "admission_fence")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertTrue(bool(report["fence_stop_error"]))
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertTrue(report["fence_recovery_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertFalse(report["manual_action_required"])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_33_fence_start_exits_zero_but_is_active_fails_never_returns_zero(self) -> None:
        """Even if `systemctl start` returns 0, `is-active != active` MUST fail recovery and NEVER exit 0."""
        with _LocalHealthServer() as health_srv:
            # Case A: Post-deploy recovery where start returns 0 but service remains failed -> rc=55!
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                orig_ctl = Path(td) / "bin" / "orig_systemctl"
                env.fake_systemctl.rename(orig_ctl)
                silent_fail_start = (
                    "#!/usr/bin/env bash\n"
                    'if [[ "${1:-}" == "start" && "${2:-}" == "' + env.fence_service + '" ]]; then\n'
                    '  echo "failed" > "' + str(env.systemd_state_dir / (env.fence_service + ".state")) + '"\n'
                    "  exit 0\n"
                    "fi\n"
                    'exec "' + str(orig_ctl) + '" "$@"\n'
                )
                env.fake_systemctl.write_text(silent_fail_start, encoding="utf-8")
                os.chmod(str(env.fake_systemctl), 0o755)

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 55)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "fence_recovery")
                self.assertTrue(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertFalse(report["fence_recovery_ok"])
                self.assertTrue(bool(report["fence_recovery_error"]))
                self.assertEqual(report["fence_service_final_state"], "failed")
                self.assertTrue(report["manual_action_required"])

            # Case B: Post-abort cleanup where start returns 0 but service stays inactive -> preserves rc=31 + reports failure!
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                orig_ctl = Path(td) / "bin" / "orig_systemctl"
                env.fake_systemctl.rename(orig_ctl)
                silent_inactive_start = (
                    "#!/usr/bin/env bash\n"
                    'if [[ "${1:-}" == "start" && "${2:-}" == "' + env.fence_service + '" ]]; then\n'
                    '  echo "inactive" > "' + str(env.systemd_state_dir / (env.fence_service + ".state")) + '"\n'
                    "  exit 0\n"
                    "fi\n"
                    'exec "' + str(orig_ctl) + '" "$@"\n'
                )
                env.fake_systemctl.write_text(silent_inactive_start, encoding="utf-8")
                os.chmod(str(env.fake_systemctl), 0o755)

                rc, report, _ = env.run_cli(
                    env_overrides={"A1_DEPLOY_FAULT_INJECT": "corrupt_backup_before_restore_open"}
                )
                self.assertEqual(rc, 31)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "restore_open")
                self.assertFalse(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertFalse(report["fence_recovery_ok"])
                self.assertEqual(report["fence_service_final_state"], "inactive")
                self.assertTrue(report["manual_action_required"])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_34_sigint_mid_deploy_exits_130_with_clean_recovery(self) -> None:
        """Real SIGINT during Stage 3 exits 130 with structured JSON report, DB lock released, and fence_service recovered."""
        import signal as _sig
        import time as _time

        with _LocalHealthServer() as health_srv:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                ready_file = Path(td) / "sigint_ready.json"
                cmd = [
                    str(WRAPPER_SCRIPT),
                    "--manifest",
                    str(env.manifest_path),
                    "--backup-root",
                    str(env.backup_root),
                    "--systemctl-bin",
                    str(env.fake_systemctl),
                    "--proc-root",
                    str(env.proc_root),
                ]
                run_env = os.environ.copy()
                run_env["A1_DEPLOY_PYTHON"] = sys.executable
                run_env["A1_DEPLOY_FAULT_INJECT"] = "pause_in_stage3_until_signal:" + str(ready_file)
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    env=run_env,
                )
                try:
                    deadline = _time.monotonic() + 10.0
                    while _time.monotonic() < deadline and not ready_file.is_file():
                        _time.sleep(0.05)
                    self.assertTrue(ready_file.is_file())
                    os.kill(proc.pid, _sig.SIGINT)
                    out, _ = proc.communicate(timeout=15)
                    self.assertEqual(proc.returncode, 130)
                    report = json.loads(out)
                    self.assertFalse(report["ok"])
                    self.assertEqual(report["interrupted_by_signal"], "SIGINT")
                    self.assertEqual(report["files_replaced"], 0)
                    self.assertEqual(report["restarts_invoked"], 0)
                    self.assertTrue(report["fence_recovery_ok"])
                    self.assertTrue(report["fence_readiness_ok"])
                    self.assertEqual(report["fence_service_final_state"], "active")
                    self.assertTrue(report["admission_fence"]["db_lock_released"])
                    self.assertEqual(env.service_state(env.fence_service), "active")
                    env.assert_zero_mutations(self, allow_readonly_systemctl=True)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()

    def test_35_initial_fence_service_non_active_states_fail_closed(self) -> None:
        """Initial fence_service in ANY non-active state fails closed rc=21 without calling systemctl stop."""
        non_active_states = ("inactive", "deactivating", "activating", "reloading", "failed", "unknown")
        with _LocalHealthServer() as health_srv:
            for bad_state in non_active_states:
                with self.subTest(fence_initial_state=bad_state):
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                        env.set_service_state(env.fence_service, bad_state)

                        rc, report, _ = env.run_cli()
                        self.assertEqual(rc, 21)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "admission_fence")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(report["fence_initial_state"], bad_state)
                        self.assertEqual(report["fence_service_final_state"], bad_state)
                        self.assertEqual(report["details"]["fence_initial_state"], bad_state)
                        self.assertEqual(report["details"]["fence_service_final_state"], bad_state)
                        self.assertFalse(report["fence_recovery_attempted"])
                        self.assertEqual(env.systemctl_stop_invocations(), [])
                        self.assertEqual(env.systemctl_start_invocations(), [])
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_36_initial_target_service_non_active_states_fail_closed(self) -> None:
        """Initial target_service in ANY non-active state fails closed rc=20 before touching fence or files."""
        non_active_states = ("activating", "deactivating", "failed", "inactive", "reloading", "unknown")
        with _LocalHealthServer() as health_srv:
            for bad_state in non_active_states:
                with self.subTest(target_initial_state=bad_state):
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                        env.set_service_state(env.service, bad_state)

                        rc, report, _ = env.run_cli()
                        self.assertEqual(rc, 20)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "preflight_checks")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(report["details"]["target_initial_state"], bad_state)
                        self.assertEqual(env.systemctl_stop_invocations(), [])
                        self.assertEqual(env.systemctl_start_invocations(), [])
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_37_post_stop_and_intermediate_fence_non_inactive_states_fail_closed(self) -> None:
        """Post-stop, before_apply, and before_restart strictly require fence_service == 'inactive'."""
        non_inactive_states = ("deactivating", "activating", "reloading", "failed", "unknown")
        with _LocalHealthServer() as health_srv:
            for bad_state in non_inactive_states:
                # Case A: Post-stop leaves fence_service in non-inactive state (even with stop rc=0) -> rc=21, 0 replaced
                with self.subTest(phase="post_stop", state=bad_state):
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                        orig_ctl = Path(td) / "bin" / "orig_systemctl"
                        env.fake_systemctl.rename(orig_ctl)
                        bad_stop_ctl = (
                            "#!/usr/bin/env bash\n"
                            'if [[ "${1:-}" == "stop" && "${2:-}" == "' + env.fence_service + '" ]]; then\n'
                            '  echo "' + bad_state + '" > "' + str(env.systemd_state_dir / (env.fence_service + ".state")) + '"\n'
                            "  exit 0\n"
                            "fi\n"
                            'exec "' + str(orig_ctl) + '" "$@"\n'
                        )
                        env.fake_systemctl.write_text(bad_stop_ctl, encoding="utf-8")
                        os.chmod(str(env.fake_systemctl), 0o755)

                        rc, report, _ = env.run_cli()
                        self.assertEqual(rc, 21)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "admission_fence")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(report["details"]["state"], bad_state)
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

                # Case B: Intermediate checkpoints before_apply & before_file_swap see non-inactive state -> rc=21, 0 replaced
                for checkpoint_name in ("before_apply", "before_file_swap"):
                    with self.subTest(phase=checkpoint_name, state=bad_state):
                        with tempfile.TemporaryDirectory() as td:
                            env = _SyntheticA1Env(Path(td), health_url=health_srv.url)

                            def drift_at_checkpoint(
                                event: str,
                                ctx: Dict[str, Any],
                                target_cp: str = checkpoint_name,
                            ) -> None:
                                if event == "before_fence_assert" and ctx.get("checkpoint") == target_cp:
                                    env.set_service_state(env.fence_service, bad_state)

                            rc, report = env.run_python_api(fault_hook=drift_at_checkpoint)
                            self.assertEqual(rc, 21)
                            self.assertFalse(report["ok"])
                            self.assertEqual(report["failed_stage"], "admission_fence")
                            self.assertEqual(report["files_replaced"], 0)
                            self.assertEqual(report["restarts_invoked"], 0)
                            self.assertEqual(report["details"]["checkpoint"], checkpoint_name)
                            self.assertEqual(report["details"]["state"], bad_state)
                            env.assert_zero_mutations(self, allow_readonly_systemctl=True)

                # Case C: Intermediate checkpoint before_restart sees non-inactive state -> rolls back code, 0 restarts
                with self.subTest(phase="before_restart", state=bad_state):
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                        hubbot_sha_before = _sha256_path(env.hubbot_db)

                        def drift_before_restart(event: str, ctx: Dict[str, Any]) -> None:
                            if event == "before_fence_assert" and ctx.get("checkpoint") == "before_restart":
                                env.set_service_state(env.fence_service, bad_state)

                        rc, report = env.run_python_api(fault_hook=drift_before_restart)
                        self.assertEqual(rc, 21)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "admission_fence")
                        self.assertEqual(report["files_rolled_back"], 2)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(report["details"]["checkpoint"], "before_restart")
                        self.assertEqual(report["details"]["state"], bad_state)
                        self.assertTrue(report["details"]["code_rolled_back_before_restart"])
                        self.assertTrue(report["details"]["rollback_succeeded"])
                        self.assertEqual(env.dest_broker.read_bytes(), env.v1_broker_bytes)
                        self.assertEqual(env.dest_org.read_bytes(), env.v1_org_bytes)
                        self.assertEqual(_sha256_path(env.hubbot_db), hubbot_sha_before)
                        self.assertEqual(env.systemctl_restart_invocations(), [])

    def test_38_omitted_or_invalid_fence_health_url_fails_closed_in_a1_profile(self) -> None:
        """When target_service != fence_service, omitting or invalidating fence_health_url fails Stage 1 (rc=10)."""
        bad_values: List[Tuple[str, Any]] = [
            ("omitted", "__OMIT__"),
            ("null", None),
            ("empty", ""),
            ("whitespace", "   "),
            ("non_http_scheme", "ftp://127.0.0.1:9000/health"),
            ("missing_host", "http:///health"),
        ]
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            for label, bad_val in bad_values:
                with self.subTest(case=label):
                    manifest = env.default_manifest()
                    if bad_val == "__OMIT__":
                        del manifest["admission_fence"]["fence_health_url"]
                    else:
                        manifest["admission_fence"]["fence_health_url"] = bad_val
                    env.write_manifest(manifest)

                    rc, report, _ = env.run_cli()
                    self.assertEqual(rc, 10)
                    self.assertFalse(report["ok"])
                    self.assertEqual(report["failed_stage"], "validate_manifest")
                    self.assertEqual(report["files_replaced"], 0)
                    self.assertEqual(report["restarts_invoked"], 0)
                    env.assert_zero_mutations(self)

    def test_39_fence_recovery_active_but_health_url_503_never_returns_zero(self) -> None:
        """Post-recovery fence_service active BUT fence_health_url returns 503 -> rc=55, fence_readiness_ok=false."""
        with _LocalHealthServer(status_code=200) as target_health, _LocalHealthServer(
            status_code=503, body=b'{"ok":false,"error":"degraded"}'
        ) as fence_health_503:
            # Case A: After deploy success -> rc=55 (NEVER 0!)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(
                    Path(td),
                    health_url=target_health.url,
                    fence_health_url=fence_health_503.url,
                )
                rc, report, _ = env.run_cli(
                    extra_args=["--health-retries", "2", "--health-retry-delay", "0.05"]
                )
                self.assertEqual(rc, 55)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "fence_recovery")
                self.assertTrue(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertFalse(report["fence_recovery_ok"])
                self.assertFalse(report["fence_readiness_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertTrue(report["manual_action_required"])
                self.assertGreaterEqual(fence_health_503.requests_seen, 2)

            # Case B: On abort error path (Stage 3 restore_open failure) -> preserves rc=31 + readiness failure
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(
                    Path(td),
                    health_url=target_health.url,
                    fence_health_url=fence_health_503.url,
                )
                rc_b, report_b, _ = env.run_cli(
                    extra_args=["--health-retries", "2", "--health-retry-delay", "0.05"],
                    env_overrides={"A1_DEPLOY_FAULT_INJECT": "corrupt_backup_before_restore_open"},
                )
                self.assertEqual(rc_b, 31)
                self.assertFalse(report_b["ok"])
                self.assertEqual(report_b["failed_stage"], "restore_open")
                self.assertFalse(report_b["target_service_restarted"])
                self.assertTrue(report_b["fence_recovery_attempted"])
                self.assertFalse(report_b["fence_recovery_ok"])
                self.assertFalse(report_b["fence_readiness_ok"])
                self.assertEqual(report_b["fence_service_final_state"], "active")
                self.assertTrue(report_b["manual_action_required"])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_40_inline_environment_hubbot_db_mismatch_fails_closed(self) -> None:
        """Inline systemd Environment=HUBBOT_DB_PATH=... mismatch is rejected fail-closed (rc=20, 0 replaced, 0 restarts)."""
        with _LocalHealthServer() as health_srv:
            # Case A: Mismatched inline Environment=HUBBOT_DB_PATH=... -> FAIL CLOSED Stage 2 (rc=20)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                wrong_hubbot_db = env.db_dir / "wrong-inline-hubbot.db"
                wconn = sqlite3.connect(str(wrong_hubbot_db))
                wconn.execute("CREATE TABLE hubbot_jobs (id INTEGER PRIMARY KEY, status TEXT)")
                wconn.commit()
                wconn.close()

                env.set_fake_systemctl(
                    fence_environment='RUST_LOG=info "HUBBOT_DB_PATH=' + str(wrong_hubbot_db) + '" OTHER="a b"'
                )

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 20)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "preflight_checks")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertEqual(report["details"]["resolved_hubbot_db_path"], str(wrong_hubbot_db))
                self.assertEqual(report["details"]["resolved_source"], "Environment")
                self.assertEqual(env.systemctl_stop_invocations(), [])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

            # Case B: Matching inline Environment=HUBBOT_DB_PATH=... (with quoted tokens) -> PASSES (rc=0)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                env.set_fake_systemctl(
                    fence_environment='RUST_LOG=info "HUBBOT_DB_PATH=' + str(env.hubbot_db) + '" EXTRA="hello world"'
                )

                rc_ok, report_ok, _ = env.run_cli()
                self.assertEqual(rc_ok, 0)
                self.assertTrue(report_ok["ok"])
                self.assertEqual(report_ok["files_replaced"], 2)
                self.assertEqual(report_ok["restarts_invoked"], 1)
                live_chk = report_ok["preflight"]["live_service_db_check"]
                self.assertTrue(live_chk["environment_checked"])
                self.assertTrue(live_chk["environment_file_checked"])
                self.assertEqual(live_chk["resolved_hubbot_db_path"], str(env.hubbot_db))
                self.assertEqual(live_chk["resolved_hubbot_db_source"], "Environment")

    def test_41_environment_files_plural_overrides_inline_environment(self) -> None:
        """Systemd EnvironmentFiles (plural) overrides inline Environment=; mismatch or missing file fails closed (rc=20)."""
        with _LocalHealthServer() as health_srv:
            # Case A: Inline Environment= matches, BUT EnvironmentFiles (plural) overrides to wrong DB -> FAIL CLOSED
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                wrong_db = env.db_dir / "override-wrong-hubbot.db"
                wconn = sqlite3.connect(str(wrong_db))
                wconn.execute("CREATE TABLE hubbot_jobs (id INTEGER PRIMARY KEY, status TEXT)")
                wconn.commit()
                wconn.close()

                override_env_file = env.app_dir / "hubbot-override.env"
                override_env_file.write_text("HUBBOT_DB_PATH=" + str(wrong_db) + "\n", encoding="utf-8")

                env.set_fake_systemctl(
                    fence_environment="HUBBOT_DB_PATH=" + str(env.hubbot_db),
                    fence_environment_files=[str(override_env_file)],
                )

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 20)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "preflight_checks")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertEqual(report["details"]["resolved_hubbot_db_path"], str(wrong_db))
                self.assertEqual(
                    report["details"]["resolved_source"],
                    "EnvironmentFiles:" + str(override_env_file),
                )
                self.assertEqual(env.systemctl_stop_invocations(), [])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

            # Case B: Inline Environment= is wrong, BUT later EnvironmentFiles (plural) overrides to canonical DB -> PASSES
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                wrong_db = env.db_dir / "stale-inline.db"
                wrong_db.write_bytes(b"not-used")
                good_env_file = env.app_dir / "hubbot-good.env"
                good_env_file.write_text("HUBBOT_DB_PATH=" + str(env.hubbot_db) + "\n", encoding="utf-8")

                env.set_fake_systemctl(
                    fence_environment="HUBBOT_DB_PATH=" + str(wrong_db),
                    fence_environment_files=[str(good_env_file)],
                )

                rc_ok, report_ok, _ = env.run_cli()
                self.assertEqual(rc_ok, 0)
                self.assertTrue(report_ok["ok"])
                live_chk = report_ok["preflight"]["live_service_db_check"]
                self.assertEqual(live_chk["resolved_hubbot_db_path"], str(env.hubbot_db))
                self.assertEqual(
                    live_chk["resolved_hubbot_db_source"],
                    "EnvironmentFiles:" + str(good_env_file),
                )

            # Case C: Missing non-ignore_errors file in EnvironmentFiles -> FAIL CLOSED (rc=20)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                missing_env = env.app_dir / "does-not-exist.env"
                env.set_fake_systemctl(
                    fence_environment="HUBBOT_DB_PATH=" + str(env.hubbot_db),
                    fence_environment_files=[str(missing_env)],
                )

                rc_m, report_m, _ = env.run_cli()
                self.assertEqual(rc_m, 20)
                self.assertFalse(report_m["ok"])
                self.assertEqual(report_m["failed_stage"], "preflight_checks")
                self.assertEqual(report_m["files_replaced"], 0)
                self.assertEqual(report_m["restarts_invoked"], 0)
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_42_target_service_inline_environment_claude_peers_db_mismatch_fails_closed(self) -> None:
        """target_service inline Environment=CLAUDE_PEERS_DB=... mismatch against peers.db fails closed (rc=20)."""
        with _LocalHealthServer() as health_srv:
            # Case A: Mismatched inline Environment=CLAUDE_PEERS_DB=... on target_service -> FAIL CLOSED (rc=20)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                wrong_peers_db = env.db_dir / "wrong-peers.db"
                pconn = sqlite3.connect(str(wrong_peers_db))
                pconn.execute("CREATE TABLE peers (id TEXT PRIMARY KEY)")
                pconn.commit()
                pconn.close()

                env.set_fake_systemctl(
                    target_environment="CLAUDE_PEERS_PORT=7899 CLAUDE_PEERS_DB=" + str(wrong_peers_db),
                )

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 20)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "preflight_checks")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertEqual(report["details"]["target_service"], env.service)
                self.assertEqual(report["details"]["resolved_peers_db_path"], str(wrong_peers_db))
                self.assertEqual(report["details"]["resolved_source"], "Environment")
                self.assertEqual(env.systemctl_stop_invocations(), [])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

            # Case B: Matching inline Environment=CLAUDE_PEERS_DB=... on target_service -> PASSES (rc=0)
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                env.set_fake_systemctl(
                    target_environment='CLAUDE_PEERS_PORT=7899 "CLAUDE_PEERS_DB=' + str(env.peers_db) + '"',
                )

                rc_ok, report_ok, _ = env.run_cli()
                self.assertEqual(rc_ok, 0)
                self.assertTrue(report_ok["ok"])
                self.assertEqual(report_ok["files_replaced"], 2)
                self.assertEqual(report_ok["restarts_invoked"], 1)
                target_chk = report_ok["preflight"]["live_service_db_check"]["target_service_db_check"]
                self.assertTrue(target_chk["environment_checked"])
                self.assertTrue(target_chk["environment_file_checked"])
                self.assertEqual(target_chk["resolved_peers_db_path"], str(env.peers_db))
                self.assertEqual(target_chk["resolved_peers_db_source"], "Environment")

            # Case C: target_service EnvironmentFiles overrides matching inline CLAUDE_PEERS_DB to wrong DB -> FAIL CLOSED
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                wrong_peers_db = env.db_dir / "override-wrong-peers.db"
                pconn = sqlite3.connect(str(wrong_peers_db))
                pconn.execute("CREATE TABLE peers (id TEXT PRIMARY KEY)")
                pconn.commit()
                pconn.close()

                bad_broker_env = env.app_dir / "broker-override.env"
                bad_broker_env.write_text("CLAUDE_PEERS_DB=" + str(wrong_peers_db) + "\n", encoding="utf-8")

                env.set_fake_systemctl(
                    target_environment="CLAUDE_PEERS_DB=" + str(env.peers_db),
                    target_environment_files=[str(bad_broker_env)],
                )

                rc_ov, report_ov, _ = env.run_cli()
                self.assertEqual(rc_ov, 20)
                self.assertFalse(report_ov["ok"])
                self.assertEqual(report_ov["failed_stage"], "preflight_checks")
                self.assertEqual(report_ov["files_replaced"], 0)
                self.assertEqual(report_ov["restarts_invoked"], 0)
                self.assertEqual(report_ov["details"]["resolved_peers_db_path"], str(wrong_peers_db))
                self.assertEqual(
                    report_ov["details"]["resolved_source"],
                    "EnvironmentFiles:" + str(bad_broker_env),
                )
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_43_unresolved_hubbot_db_env_fails_closed_dry_run_and_live(self) -> None:
        """Unresolved/empty HUBBOT_DB_PATH on fence_service fails closed (rc=20) on BOTH --dry-run and live."""
        with _LocalHealthServer() as health_srv:
            for extra_args, mode_label in ((["--dry-run"], "dry_run"), ([], "live")):
                with self.subTest(mode=mode_label):
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                        env.set_fake_systemctl(
                            fence_environment="",
                            fence_environment_files=[],
                        )

                        rc, report, _ = env.run_cli(extra_args=extra_args)
                        self.assertEqual(rc, 20)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "preflight_checks")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(report["details"]["fence_service"], env.fence_service)
                        self.assertEqual(report["details"]["env_var"], "HUBBOT_DB_PATH")
                        self.assertEqual(env.systemctl_stop_invocations(), [])
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_44_unresolved_claude_peers_db_env_fails_closed_dry_run_and_live(self) -> None:
        """Unresolved/empty CLAUDE_PEERS_DB on target_service (target != fence) fails closed (rc=20) on BOTH --dry-run and live."""
        with _LocalHealthServer() as health_srv:
            for extra_args, mode_label in ((["--dry-run"], "dry_run"), ([], "live")):
                with self.subTest(mode=mode_label):
                    with tempfile.TemporaryDirectory() as td:
                        env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                        env.set_fake_systemctl(
                            target_environment="",
                            target_environment_files=[],
                        )

                        rc, report, _ = env.run_cli(extra_args=extra_args)
                        self.assertEqual(rc, 20)
                        self.assertFalse(report["ok"])
                        self.assertEqual(report["failed_stage"], "preflight_checks")
                        self.assertEqual(report["files_replaced"], 0)
                        self.assertEqual(report["restarts_invoked"], 0)
                        self.assertEqual(report["details"]["target_service"], env.service)
                        self.assertEqual(report["details"]["env_var"], "CLAUDE_PEERS_DB")
                        self.assertEqual(env.systemctl_stop_invocations(), [])
                        env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_45_target_equals_fence_hubbot_uses_hubbot_db_path_not_claude_peers_db(self) -> None:
        """When target_service == fence_service, require HUBBOT_DB_PATH (NOT CLAUDE_PEERS_DB) and fail closed rc=20 if missing."""
        with _LocalHealthServer() as health_srv:
            # Case A: target_service == fence_service with ONLY HUBBOT_DB_PATH (no CLAUDE_PEERS_DB anywhere) -> PASSES
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                manifest = env.default_manifest()
                manifest["exec_check"]["service"] = env.fence_service
                del manifest["admission_fence"]["fence_health_url"]
                env.write_manifest(manifest)

                env.set_fake_systemctl(
                    fence_environment="HUBBOT_DB_PATH=" + str(env.hubbot_db),
                    target_environment="",
                    target_environment_files=[],
                )

                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 0)
                self.assertTrue(report["ok"])
                self.assertEqual(report["files_replaced"], 2)
                self.assertEqual(report["restarts_invoked"], 1)
                resolved_ids = report["resolved_live_db_identities"]
                self.assertEqual(resolved_ids["fence_service"]["service"], env.fence_service)
                self.assertEqual(resolved_ids["fence_service"]["env_var"], "HUBBOT_DB_PATH")
                self.assertEqual(resolved_ids["fence_service"]["resolved_path"], str(env.hubbot_db))
                self.assertEqual(resolved_ids["target_service"]["service"], env.fence_service)
                self.assertEqual(resolved_ids["target_service"]["env_var"], "HUBBOT_DB_PATH")
                self.assertEqual(resolved_ids["target_service"]["resolved_path"], str(env.hubbot_db))
                self.assertEqual(
                    resolved_ids["target_service"]["identity"]["realpath"],
                    os.path.realpath(str(env.hubbot_db)),
                )

            # Case B: target_service == fence_service with HUBBOT_DB_PATH missing (even if CLAUDE_PEERS_DB exists) -> FAIL CLOSED rc=20
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                manifest = env.default_manifest()
                manifest["exec_check"]["service"] = env.fence_service
                del manifest["admission_fence"]["fence_health_url"]
                env.write_manifest(manifest)

                env.set_fake_systemctl(
                    fence_environment="CLAUDE_PEERS_DB=" + str(env.peers_db),
                    fence_environment_files=[],
                )

                rc_fail, report_fail, _ = env.run_cli()
                self.assertEqual(rc_fail, 20)
                self.assertFalse(report_fail["ok"])
                self.assertEqual(report_fail["failed_stage"], "preflight_checks")
                self.assertEqual(report_fail["files_replaced"], 0)
                self.assertEqual(report_fail["restarts_invoked"], 0)
                self.assertEqual(report_fail["details"]["env_var"], "HUBBOT_DB_PATH")
                self.assertEqual(env.systemctl_stop_invocations(), [])
                env.assert_zero_mutations(self, allow_readonly_systemctl=True)

    def test_46_dry_run_and_live_emit_resolved_identities_and_waiting_jobs_continuity(self) -> None:
        """Dry-run and live emit resolved_live_db_identities, pre_deploy_target_file_hashes, and hubbot_continuity pre/post."""
        with _LocalHealthServer() as health_srv:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td), health_url=health_srv.url)
                # Add optional kind column, seed 'waiting' jobs, and create hubbot_pending_report_inbox rows
                conn = sqlite3.connect(str(env.hubbot_db))
                try:
                    conn.execute("ALTER TABLE hubbot_jobs ADD COLUMN kind TEXT")
                    conn.execute(
                        "INSERT INTO hubbot_jobs (id, title, status, kind) VALUES (10, 'wait-a', 'waiting', 'delegate')"
                    )
                    conn.execute(
                        "INSERT INTO hubbot_jobs (id, title, status, kind) VALUES (20, 'wait-b', 'waiting', 'watch')"
                    )
                    conn.execute(
                        "CREATE TABLE hubbot_pending_report_inbox ("
                        "id INTEGER PRIMARY KEY, payload TEXT NOT NULL)"
                    )
                    conn.execute(
                        "INSERT INTO hubbot_pending_report_inbox (id, payload) VALUES (101, 'r1'), (102, 'r2')"
                    )
                    conn.commit()
                finally:
                    conn.close()

                expected_waiting = [
                    {"id": 10, "status": "waiting", "kind": "delegate"},
                    {"id": 20, "status": "waiting", "kind": "watch"},
                ]
                expected_inbox = {
                    "table_present": True,
                    "count": 2,
                    "ids": [101, 102],
                }
                expected_pre_hashes = {
                    os.path.realpath(str(env.dest_broker)): _sha256_bytes(env.v1_broker_bytes),
                    os.path.realpath(str(env.dest_org)): _sha256_bytes(env.v1_org_bytes),
                }

                # 1. --dry-run check
                rc_dry, report_dry, _ = env.run_cli(extra_args=["--dry-run"])
                self.assertEqual(rc_dry, 0)
                self.assertTrue(report_dry["ok"])
                self.assertTrue(report_dry["dry_run"])
                self.assertEqual(report_dry["files_replaced"], 0)
                self.assertEqual(report_dry["restarts_invoked"], 0)

                dry_ids = report_dry["resolved_live_db_identities"]
                self.assertEqual(dry_ids, report_dry["preflight"]["resolved_live_db_identities"])
                self.assertIsNotNone(dry_ids["fence_service"])
                self.assertIsNotNone(dry_ids["target_service"])
                self.assertEqual(dry_ids["fence_service"]["service"], env.fence_service)
                self.assertEqual(dry_ids["fence_service"]["env_var"], "HUBBOT_DB_PATH")
                self.assertEqual(
                    dry_ids["fence_service"]["identity"]["realpath"],
                    os.path.realpath(str(env.hubbot_db)),
                )
                self.assertEqual(dry_ids["target_service"]["service"], env.service)
                self.assertEqual(dry_ids["target_service"]["env_var"], "CLAUDE_PEERS_DB")
                self.assertEqual(
                    dry_ids["target_service"]["identity"]["realpath"],
                    os.path.realpath(str(env.peers_db)),
                )
                self.assertEqual(report_dry["pre_deploy_target_file_hashes"], expected_pre_hashes)
                self.assertEqual(
                    report_dry["preflight"]["pre_deploy_target_file_hashes"],
                    expected_pre_hashes,
                )
                self.assertEqual(
                    report_dry["hubbot_continuity_pre"]["waiting_jobs"], expected_waiting
                )
                self.assertEqual(
                    report_dry["hubbot_continuity_pre"]["pending_report_inbox"], expected_inbox
                )
                self.assertEqual(
                    report_dry["preflight"]["hubbot_continuity_pre"],
                    report_dry["hubbot_continuity_pre"],
                )
                self.assertIsNone(report_dry["hubbot_continuity_post"])
                self.assertIsNone(report_dry["waiting_jobs_preserved"])

                # 2. Live apply check
                rc_live, report_live, _ = env.run_cli()
                self.assertEqual(rc_live, 0)
                self.assertTrue(report_live["ok"])
                self.assertFalse(report_live["dry_run"])
                self.assertEqual(report_live["files_replaced"], 2)
                self.assertEqual(report_live["restarts_invoked"], 1)

                live_ids = report_live["resolved_live_db_identities"]
                self.assertEqual(live_ids, dry_ids)
                self.assertEqual(report_live["pre_deploy_target_file_hashes"], expected_pre_hashes)
                self.assertEqual(
                    report_live["hubbot_continuity_pre"]["waiting_jobs"], expected_waiting
                )
                self.assertEqual(
                    report_live["hubbot_continuity_pre"]["pending_report_inbox"], expected_inbox
                )
                self.assertEqual(
                    report_live["hubbot_continuity_post"]["waiting_jobs"], expected_waiting
                )
                self.assertEqual(
                    report_live["hubbot_continuity_post"]["pending_report_inbox"], expected_inbox
                )
                self.assertEqual(
                    report_live["post_verify"]["hubbot_continuity_post"],
                    report_live["hubbot_continuity_post"],
                )
                self.assertTrue(report_live["waiting_jobs_preserved"])
                self.assertTrue(report_live["post_verify"]["waiting_jobs_preserved"])


if __name__ == "__main__":
    unittest.main()
