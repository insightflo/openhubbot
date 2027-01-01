#!/usr/bin/env python3
"""Comprehensive fault-injection, end-to-end, and Python 3.9 AST tests for A1 fail-closed deploy guard."""

import ast
import hashlib
import http.server
import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import tokenize
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "a1_safe_deploy.py"
WRAPPER_SCRIPT = REPO_ROOT / "scripts" / "a1_safe_deploy.sh"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_path(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


class _HealthHandler(http.server.BaseHTTPRequestHandler):
    status_code = 200
    body = b'{"ok":true}'

    def do_GET(self) -> None:
        if self.path == "/health":
            self.send_response(self.status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(self.body)))
            self.end_headers()
            self.wfile.write(self.body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        return


class _SyntheticA1Env:
    """Self-contained synthetic A1 fixture with SQLite DBs, files, fake systemctl, and /proc."""

    def __init__(self, tmp_dir: Path) -> None:
        self.root = tmp_dir
        self.app_dir = tmp_dir / "app"
        self.stage_dir = tmp_dir / "stage"
        self.db_dir = tmp_dir / "dbs"
        self.backup_root = tmp_dir / "backups"
        self.proc_root = tmp_dir / "proc"
        self.bin_dir = tmp_dir / "bin"
        self.service = "peers-broker.service"
        self.main_pid = 4242

        for d in (self.app_dir, self.stage_dir, self.db_dir, self.backup_root, self.proc_root, self.bin_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Pre-deploy live files
        self.dest_broker = self.app_dir / "broker.ts"
        self.dest_org = self.app_dir / "org_corrections.ts"
        self.extra_env = self.app_dir / "hub.env"

        self.v1_broker_bytes = b"// broker v1 live\nexport const VERSION = '1.0.0';\n"
        self.v1_org_bytes = b"// org_corrections v1 live\nexport const MODE = 'v1';\n"
        self.hub_env_bytes = b"PEERS_PORT=7899\nPEERS_MODE=prod\n"

        self.dest_broker.write_bytes(self.v1_broker_bytes)
        self.dest_org.write_bytes(self.v1_org_bytes)
        self.extra_env.write_bytes(self.hub_env_bytes)

        # Candidate v2 staged files
        self.src_broker = self.stage_dir / "broker.ts"
        self.src_org = self.stage_dir / "org_corrections.ts"
        self.v2_broker_bytes = b"// broker v2 deployed\nexport const VERSION = '2.0.0';\n"
        self.v2_org_bytes = b"// org_corrections v2 deployed\nexport const MODE = 'v2';\n"
        self.src_broker.write_bytes(self.v2_broker_bytes)
        self.src_org.write_bytes(self.v2_org_bytes)

        # Real SQLite DBs: peers.db (WAL mode) + hubbot-rust.db
        self.peers_db = self.db_dir / "peers.db"
        self.hubbot_db = self.db_dir / "hubbot-rust.db"
        self._init_peers_db()
        self._init_hubbot_db()

        # Synthetic /proc/<MainPID>
        self.set_proc_cmdline([b"/usr/local/bin/bun", b"run", b"broker.ts", b"--port", b"7899"], self.app_dir)

        # Fake systemctl logging EVERY call
        self.systemctl_log = tmp_dir / "systemctl.log"
        self.fake_systemctl = self.bin_dir / "systemctl"
        self._write_fake_systemctl(active_state="active", main_pid=self.main_pid)

        self.manifest_path = tmp_dir / "deploy-manifest.json"
        self.write_manifest(self.default_manifest())

    def _init_peers_db(self) -> None:
        conn = sqlite3.connect(str(self.peers_db))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE peers (id TEXT PRIMARY KEY, name TEXT NOT NULL)")
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        conn.execute("INSERT INTO peers (id, name) VALUES ('p1', 'hubbot')")
        conn.execute("INSERT INTO messages (id, body) VALUES (1, 'hello'), (2, 'world')")
        conn.commit()
        conn.close()

    def _init_hubbot_db(self) -> None:
        conn = sqlite3.connect(str(self.hubbot_db))
        conn.execute("PRAGMA journal_mode=WAL")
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

    def set_proc_cmdline(self, argv_bytes: List[bytes], cwd_dir: Path) -> None:
        pid_dir = self.proc_root / str(self.main_pid)
        pid_dir.mkdir(parents=True, exist_ok=True)
        (pid_dir / "cmdline").write_bytes(b"\x00".join(argv_bytes) + b"\x00")
        cwd_link = pid_dir / "cwd"
        if cwd_link.exists() or cwd_link.is_symlink():
            cwd_link.unlink()
        os.symlink(str(cwd_dir), str(cwd_link))

    def _write_fake_systemctl(self, active_state: str, main_pid: int) -> None:
        script = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            'echo "$*" >> "' + str(self.systemctl_log) + '"\n'
            'cmd="${1:-}"\n'
            'if [[ "$cmd" == "restart" ]]; then\n'
            "  exit 0\n"
            'elif [[ "$cmd" == "is-active" ]]; then\n'
            '  echo "' + active_state + '"\n'
            '  if [[ "' + active_state + '" == "active" ]]; then exit 0; else exit 3; fi\n'
            'elif [[ "$cmd" == "show" ]]; then\n'
            '  echo "MainPID=' + str(main_pid) + '"\n'
            '  echo "ExecStart={ path=/usr/local/bin/bun ; argv[]=/usr/local/bin/bun run broker.ts ; ignore_errors=no }"\n'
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
                    "required_tables": ["peers", "messages"],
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
            "backup_extra_files": [str(self.extra_env), str(self.dest_broker)],
            "hubbot_db_path": str(self.hubbot_db),
            "min_free_bytes": 1024,
        }

    def write_manifest(self, data: Dict[str, Any]) -> None:
        self.manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def systemctl_invocations(self) -> List[str]:
        if not self.systemctl_log.exists():
            return []
        return [ln for ln in self.systemctl_log.read_text(encoding="utf-8").splitlines() if ln.strip()]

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

    def assert_zero_mutations(self, tc: unittest.TestCase) -> None:
        tc.assertEqual(self.dest_broker.read_bytes(), self.v1_broker_bytes)
        tc.assertEqual(self.dest_org.read_bytes(), self.v1_org_bytes)
        tc.assertEqual(self.extra_env.read_bytes(), self.hub_env_bytes)
        tc.assertEqual(self.systemctl_invocations(), [])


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
            # exec_check still requires broker.ts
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
            env.assert_zero_mutations(self)

    def test_4_fault_backup_write_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                # Root bypasses 0555 dir permissions; replace backup_root with a regular file so mkdir fails
                env.backup_root.rmdir()
                env.backup_root.write_text("not-a-directory", encoding="utf-8")
                restore_chmod = False
            else:
                os.chmod(str(env.backup_root), 0o555)
                restore_chmod = True

            try:
                rc, report, _ = env.run_cli()
                self.assertEqual(rc, 30)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "backup_and_verify")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                env.assert_zero_mutations(self)
            finally:
                if restore_chmod:
                    os.chmod(str(env.backup_root), 0o700)

    def test_5a_fault_corrupt_sqlite_db_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            # Overwrite peers.db with corrupt non-SQLite bytes
            env.peers_db.write_bytes(b"CORRUPT_DATABASE_BYTES_NOT_SQLITE" * 64)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 30)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "backup_and_verify")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

    def test_5b_fault_corrupt_sqlite_db_missing_required_table(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            manifest = env.default_manifest()
            manifest["databases"][0]["required_tables"] = ["peers", "messages", "missing_critical_table"]
            env.write_manifest(manifest)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 31)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "restore_open")
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            env.assert_zero_mutations(self)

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
            env.assert_zero_mutations(self)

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
            env.assert_zero_mutations(self)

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
            self.assertEqual(report["files_replaced"], 0)
            self.assertEqual(report["restarts_invoked"], 0)
            self.assertEqual(
                report["completed_stages"],
                ["validate_manifest", "preflight_checks", "backup_and_verify"],
            )
            self.assertTrue(Path(report["backup_manifest_path"]).is_file())
            env.assert_zero_mutations(self)

    def test_10_happy_path_end_to_end(self) -> None:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _HealthHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as td:
                env = _SyntheticA1Env(Path(td))
                health_url = "http://127.0.0.1:" + str(port) + "/health"

                rc, report, _ = env.run_cli(
                    extra_args=["--health-url", health_url, "--health-retries", "2"],
                    use_wrapper=True,
                )
                self.assertEqual(rc, 0)
                self.assertTrue(report["ok"])
                self.assertFalse(report["dry_run"])
                self.assertEqual(report["files_replaced"], 2)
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
                backup_manifest_path = Path(report["backup_manifest_path"])
                self.assertTrue(backup_manifest_path.is_file())
                b_manifest = json.loads(backup_manifest_path.read_text(encoding="utf-8"))
                self.assertEqual(b_manifest["schema_version"], 1)
                self.assertEqual(len(b_manifest["databases"]), 2)

                db_by_name = {d["name"]: d for d in b_manifest["databases"]}
                self.assertTrue(db_by_name["peers.db"]["restore_open_ok"])
                self.assertEqual(db_by_name["peers.db"]["integrity_check"], "ok")
                self.assertEqual(db_by_name["peers.db"]["required_tables_counts"], {"peers": 1, "messages": 2})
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

                # Verify destination files replaced atomically with v2 bytes
                self.assertEqual(env.dest_broker.read_bytes(), env.v2_broker_bytes)
                self.assertEqual(env.dest_org.read_bytes(), env.v2_org_bytes)

                # Verify systemctl restart invoked EXACTLY ONCE
                calls = env.systemctl_invocations()
                restart_calls = [c for c in calls if c.startswith("restart ")]
                self.assertEqual(restart_calls, ["restart " + env.service])

                # Verify post_verify executed path, SHA-256, health HTTP 200, and live DB quick_check
                pv = report["post_verify"]
                self.assertEqual(pv["actual_executed_path"], os.path.realpath(str(env.dest_broker)))
                self.assertEqual(pv["actual_executed_sha256"], _sha256_bytes(env.v2_broker_bytes))
                self.assertEqual(pv["health"]["status"], 200)
                self.assertEqual([d["quick_check"] for d in pv["db_quick_checks"]], ["ok", "ok"])
        finally:
            server.shutdown()
            server.server_close()

    def test_11_post_verify_catches_proc_executing_wrong_script(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env = _SyntheticA1Env(Path(td))
            wrong_script = env.app_dir / "broker.remote-hub.ts"
            wrong_script.write_bytes(b"// stale script\n")
            # Process actually executes broker.remote-hub.ts instead of broker.ts
            env.set_proc_cmdline([b"/usr/local/bin/bun", b"run", b"broker.remote-hub.ts"], env.app_dir)

            rc, report, _ = env.run_cli()
            self.assertEqual(rc, 60)
            self.assertFalse(report["ok"])
            self.assertEqual(report["failed_stage"], "post_verify")
            self.assertEqual(
                report["details"]["actual_executed_path"],
                os.path.realpath(str(wrong_script)),
            )

    def test_12_python39_ast_and_tokenize_compatibility(self) -> None:
        source = DEPLOY_SCRIPT.read_text(encoding="utf-8")

        # 1. Must parse cleanly with Python 3.9 grammar
        tree = ast.parse(source, filename=str(DEPLOY_SCRIPT), feature_version=(3, 9))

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


if __name__ == "__main__":
    unittest.main()
