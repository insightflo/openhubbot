#!/usr/bin/env python3
"""Real-OS-process non-A1 synthetic end-to-end verification for A1 fail-closed deploy guard.

Unlike fake no-op systemctl unit tests, this suite runs REAL OS processes:
- REAL `bun broker.remote-hub.ts` bound to an ephemeral localhost port with a real WAL `peers.db`
- REAL separate Python SQLite WAL worker process continuously polling/writing `hubbot-rust.db`
  and serving a real localhost `/health` endpoint (mimicking `peers-hubbot` Rust sidecar)
- REAL process-manager `systemctl` wrapper over live OS PIDs, real `SIGTERM`/`SIGKILL`,
  real `/proc`-style `cmdline`/`cwd` backed by actual live PIDs, and real in-band SQLite lock probes.
"""

import hashlib
import json
import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "a1_safe_deploy.py"
WRAPPER_SCRIPT = REPO_ROOT / "scripts" / "a1_safe_deploy.sh"
BUN_BIN = shutil.which("bun") or ""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_path(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _alloc_ephemeral_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # Guard against un-reaped zombie processes on POSIX/macOS
    try:
        out = subprocess.check_output(
            ["ps", "-o", "stat=", "-p", str(pid)],
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=5,
        ).strip()
        if not out or out.startswith("Z"):
            return False
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _ps_args(pid: int) -> str:
    try:
        return subprocess.check_output(
            ["ps", "-o", "args=", "-p", str(pid)],
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _http_get_json(url: str, timeout: float = 2.0) -> Tuple[int, Dict[str, Any]]:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = int(resp.getcode())
        body = resp.read().decode("utf-8", errors="replace")
        return status, json.loads(body)


def _wait_http_200(url: str, timeout: float = 10.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_err: Optional[Exception] = None
    while time.monotonic() < deadline:
        try:
            status, payload = _http_get_json(url, timeout=1.0)
            if status == 200:
                return payload
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last_err = exc
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for HTTP 200 from " + url + ": " + str(last_err))


def _wait_file_json(path: Path, timeout: float = 15.0) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        time.sleep(0.05)
    raise AssertionError("Timed out waiting for ready marker file: " + str(path))


def _probe_sqlite_write_locked(db_path: Path, timeout: float = 0.05) -> bool:
    """Return True iff an out-of-band BEGIN IMMEDIATE hits SQLITE_BUSY / database is locked."""
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(str(db_path), isolation_level=None, timeout=timeout)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
        return False
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return True
        raise
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


# Real OS worker script mimicking `peers-hubbot` (WAL SQLite writer + localhost /health + SIGTERM handler)
_HUBBOT_WAL_WORKER_CODE = r'''#!/usr/bin/env python3
import http.server
import json
import os
import signal
import sqlite3
import sys
import threading
import time


def main() -> int:
    db_path = os.environ["HUBBOT_DB_PATH"]
    port = int(os.environ["WORKER_PORT"])
    ignore_sigterm = os.environ.get("WORKER_IGNORE_SIGTERM", "0") == "1"
    crash_on_start = os.environ.get("WORKER_CRASH_ON_START", "0") == "1"
    health_status = int(os.environ.get("WORKER_HEALTH_STATUS", "200"))

    if crash_on_start:
        sys.stderr.write("worker simulated crash on startup\n")
        sys.stderr.flush()
        return 1

    stop_event = threading.Event()

    if ignore_sigterm:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    else:
        def _on_sigterm(_signum, _frame):
            stop_event.set()
        signal.signal(signal.SIGTERM, _on_sigterm)
        signal.signal(signal.SIGINT, _on_sigterm)

    conn = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 2000")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hubbot_jobs ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "title TEXT NOT NULL, "
        "status TEXT NOT NULL)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS hubbot_worker_heartbeats ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "pid INTEGER NOT NULL, "
        "ts REAL NOT NULL)"
    )
    conn.commit()
    db_lock = threading.Lock()

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                with db_lock:
                    row = conn.execute("SELECT COUNT(*) FROM hubbot_worker_heartbeats").fetchone()
                    hb_count = int(row[0]) if row else 0
                payload = json.dumps(
                    {
                        "ok": health_status == 200,
                        "runtime": "synthetic-hubbot-wal-worker",
                        "pid": os.getpid(),
                        "heartbeats": hb_count,
                        "health_status": health_status,
                    }
                ).encode("utf-8")
                self.send_response(health_status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, fmt, *args):
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        while not stop_event.is_set():
            with db_lock:
                # Poll hubbot_jobs & write WAL heartbeat row (mimics live sidecar DB activity)
                conn.execute("SELECT COUNT(*) FROM hubbot_jobs WHERE status IN ('running','queued')").fetchone()
                conn.execute(
                    "INSERT INTO hubbot_worker_heartbeats (pid, ts) VALUES (?, ?)",
                    (os.getpid(), time.time()),
                )
                conn.commit()
            stop_event.wait(0.08)
    finally:
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        try:
            with db_lock:
                conn.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''


# Real OS process-manager wrapper mimicking systemd `systemctl` over genuine live PIDs
_REAL_SYSTEMCTL_CODE = r'''#!/usr/bin/env python3
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        out = subprocess.check_output(
            ["ps", "-o", "stat=", "-p", str(pid)],
            stderr=subprocess.DEVNULL,
            universal_newlines=True,
            timeout=5,
        ).strip()
        if not out or out.startswith("Z"):
            return False
    except Exception:
        return False
    return True


def _log_event(events_path: Path, event: dict) -> None:
    event["ts"] = time.time()
    with events_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, sort_keys=True) + "\n")


def _probe_db_locked(db_path: str) -> bool:
    conn = None
    try:
        conn = sqlite3.connect(db_path, isolation_level=None, timeout=0.05)
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("ROLLBACK")
        return False
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return True
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _wait_health_ok(url: str, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if int(resp.getcode()) == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def _read_pid(state_dir: Path, svc: str) -> int:
    p = state_dir / (svc + ".pid")
    if not p.is_file():
        return 0
    try:
        return int(p.read_text(encoding="utf-8").strip())
    except ValueError:
        return 0


def _read_state(state_dir: Path, svc: str) -> str:
    p = state_dir / (svc + ".state")
    if not p.is_file():
        return "inactive"
    return p.read_text(encoding="utf-8").strip() or "inactive"


def _write_state(state_dir: Path, svc: str, state: str) -> None:
    (state_dir / (svc + ".state")).write_text(state + "\n", encoding="utf-8")


def _remove_proc_entry(proc_root: Path, pid: int) -> None:
    if pid <= 0:
        return
    pdir = proc_root / str(pid)
    if pdir.exists():
        shutil.rmtree(str(pdir), ignore_errors=True)


def _write_proc_entry(proc_root: Path, pid: int, cmd: list, cwd: str) -> None:
    pdir = proc_root / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    raw = b"\x00".join(arg.encode("utf-8") for arg in cmd) + b"\x00"
    (pdir / "cmdline").write_bytes(raw)
    cwd_link = pdir / "cwd"
    if cwd_link.exists() or cwd_link.is_symlink():
        cwd_link.unlink()
    os.symlink(cwd, str(cwd_link))


def _live_state(state_dir: Path, proc_root: Path, svc: str) -> tuple:
    pid = _read_pid(state_dir, svc)
    recorded = _read_state(state_dir, svc)
    if pid > 0 and _pid_alive(pid):
        if recorded in ("deactivating", "activating", "reloading"):
            return recorded, pid
        return "active", pid
    if pid > 0:
        _remove_proc_entry(proc_root, pid)
        pid_file = state_dir / (svc + ".pid")
        if pid_file.exists():
            pid_file.unlink()
    if recorded in ("active", "deactivating", "activating", "reloading"):
        recorded = "failed"
        _write_state(state_dir, svc, "failed")
    return recorded, 0


def _stop_service(cfg: dict, state_dir: Path, proc_root: Path, events_path: Path, svc: str) -> int:
    svc_cfg = cfg["services"][svc]
    st, pid = _live_state(state_dir, proc_root, svc)
    if st != "active" or pid <= 0:
        if st == "deactivating" and pid > 0:
            _log_event(events_path, {"cmd": "stop", "service": svc, "still_deactivating_pid": pid, "rc": 0})
            return 0
        _write_state(state_dir, svc, "inactive")
        _log_event(events_path, {"cmd": "stop", "service": svc, "already_stopped": True, "rc": 0})
        return 0

    stop_wait = float(svc_cfg.get("stop_wait_sec", 5.0))
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass

    deadline = time.monotonic() + stop_wait
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            _remove_proc_entry(proc_root, pid)
            pid_file = state_dir / (svc + ".pid")
            if pid_file.exists():
                pid_file.unlink()
            _write_state(state_dir, svc, "inactive")
            _log_event(events_path, {"cmd": "stop", "service": svc, "stopped_pid": pid, "rc": 0})
            return 0
        time.sleep(0.05)

    if svc_cfg.get("stuck_deactivating_on_stop"):
        _write_state(state_dir, svc, "deactivating")
        _log_event(
            events_path,
            {"cmd": "stop", "service": svc, "stuck_deactivating_pid": pid, "rc": 0},
        )
        return 0

    # Process refused SIGTERM and is still alive!
    sys.stderr.write("Failed to stop " + svc + ": PID " + str(pid) + " ignored SIGTERM\n")
    _log_event(events_path, {"cmd": "stop", "service": svc, "stuck_pid": pid, "rc": 1})
    return 1


def _start_service(cfg: dict, state_dir: Path, proc_root: Path, events_path: Path, svc: str) -> int:
    svc_cfg = cfg["services"][svc]
    st, existing_pid = _live_state(state_dir, proc_root, svc)
    if st == "active" and existing_pid > 0:
        _log_event(events_path, {"cmd": "start", "service": svc, "already_active_pid": existing_pid, "rc": 0})
        return 0
    if st in ("deactivating", "activating", "reloading") and existing_pid > 0:
        sys.stderr.write("Cannot start " + svc + ": unit stuck in state " + st + "\n")
        _log_event(events_path, {"cmd": "start", "service": svc, "stuck_state": st, "rc": 1})
        return 1

    # Check dynamic per-service override file (lets tests flip CRASH_ON_START / WORKER_HEALTH_STATUS after boot)
    override_path = state_dir / (svc + ".env_override.json")
    env_overrides = {}
    if override_path.is_file():
        env_overrides = json.loads(override_path.read_text(encoding="utf-8"))

    cmd = list(svc_cfg["cmd"])
    cwd = str(svc_cfg["cwd"])
    proc_env = os.environ.copy()
    for k, v in svc_cfg.get("env", {}).items():
        proc_env[str(k)] = str(v)
    for k, v in env_overrides.items():
        proc_env[str(k)] = str(v)

    log_path = state_dir / (svc + ".log")
    log_fh = log_path.open("ab")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=proc_env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=log_fh,
            start_new_session=True,
        )
    finally:
        log_fh.close()

    # Wait briefly for immediate crash-on-start or HTTP /health readiness
    health_url = svc_cfg.get("health_url")
    allow_non_200_health_on_start = str(proc_env.get("WORKER_HEALTH_STATUS", "200")) != "200"
    startup_deadline = time.monotonic() + float(svc_cfg.get("start_wait_sec", 10.0))
    ready = False
    while time.monotonic() < startup_deadline:
        if proc.poll() is not None:
            _write_state(state_dir, svc, "failed")
            _log_event(
                events_path,
                {"cmd": "start", "service": svc, "failed_pid": proc.pid, "exit_code": proc.returncode, "rc": 1},
            )
            sys.stderr.write("Service " + svc + " crashed during startup (exit=" + str(proc.returncode) + ")\n")
            return 1
        if health_url:
            try:
                with urllib.request.urlopen(health_url, timeout=0.8) as resp:
                    if int(resp.getcode()) == 200 or allow_non_200_health_on_start:
                        ready = True
                        break
            except urllib.error.HTTPError:
                if allow_non_200_health_on_start:
                    # Server is listening and actively returning HTTP 503 (mimics systemd Type=simple active unit)
                    ready = True
                    break
            except Exception:
                pass
        else:
            ready = True
            break
        time.sleep(0.1)

    if not ready or not _pid_alive(proc.pid):
        _write_state(state_dir, svc, "failed")
        _log_event(events_path, {"cmd": "start", "service": svc, "failed_pid": proc.pid, "rc": 1})
        sys.stderr.write("Service " + svc + " failed to become healthy within timeout\n")
        return 1

    (state_dir / (svc + ".pid")).write_text(str(proc.pid) + "\n", encoding="utf-8")
    _write_state(state_dir, svc, "active")
    _write_proc_entry(proc_root, proc.pid, cmd, cwd)

    # Record whether hubbot-rust.db BEGIN IMMEDIATE write lock is actively held RIGHT NOW
    hubbot_db_probe = cfg.get("hubbot_db_path")
    db_locked_now = _probe_db_locked(hubbot_db_probe) if hubbot_db_probe else None
    _log_event(
        events_path,
        {
            "cmd": "start",
            "service": svc,
            "new_pid": proc.pid,
            "health_ok": True,
            "hubbot_db_locked_now": db_locked_now,
            "rc": 0,
        },
    )
    return 0


def main() -> int:
    cfg_path = Path(os.environ["REAL_SYSTEMCTL_CONFIG"])
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    state_dir = Path(cfg["state_dir"])
    proc_root = Path(cfg["proc_root"])
    events_path = Path(cfg["events_path"])

    args = sys.argv[1:]
    if not args:
        return 1
    cmd = args[0]

    if cmd == "is-active" and len(args) >= 2:
        svc = args[1]
        st, _ = _live_state(state_dir, proc_root, svc)
        sys.stdout.write(st + "\n")
        return 0 if st == "active" else 3

    if cmd == "stop" and len(args) >= 2:
        return _stop_service(cfg, state_dir, proc_root, events_path, args[1])

    if cmd == "start" and len(args) >= 2:
        return _start_service(cfg, state_dir, proc_root, events_path, args[1])

    if cmd == "restart" and len(args) >= 2:
        svc = args[1]
        old_st, old_pid = _live_state(state_dir, proc_root, svc)
        rc_stop = _stop_service(cfg, state_dir, proc_root, events_path, svc)
        if rc_stop != 0:
            return rc_stop
        rc_start = _start_service(cfg, state_dir, proc_root, events_path, svc)
        new_st, new_pid = _live_state(state_dir, proc_root, svc)
        hubbot_db_probe = cfg.get("hubbot_db_path")
        db_locked_now = _probe_db_locked(hubbot_db_probe) if hubbot_db_probe else None
        fence_svc_name = cfg.get("fence_service")
        fence_st_now = _live_state(state_dir, proc_root, fence_svc_name)[0] if fence_svc_name else None
        _log_event(
            events_path,
            {
                "cmd": "restart",
                "service": svc,
                "old_pid": old_pid,
                "new_pid": new_pid,
                "new_state": new_st,
                "hubbot_db_locked_during_broker_restart_and_health": db_locked_now,
                "worker_state_during_broker_restart": fence_st_now,
                "rc": rc_start,
            },
        )
        return rc_start

    if cmd == "show":
        prop = ""
        value_only = False
        svc = ""
        idx = 1
        while idx < len(args):
            tok = args[idx]
            if tok == "-p" and idx + 1 < len(args):
                prop = args[idx + 1]
                idx += 2
            elif tok == "--value":
                value_only = True
                idx += 1
            else:
                svc = tok
                idx += 1
        if svc not in cfg["services"]:
            return 1
        svc_cfg = cfg["services"][svc]
        _, pid = _live_state(state_dir, proc_root, svc)
        exec_start = str(svc_cfg["exec_start"])
        wd = str(svc_cfg["cwd"])
        inline_env = str(svc_cfg.get("environment", ""))
        env_files_raw = svc_cfg.get("environment_files")
        if env_files_raw is None:
            single_env_file = str(svc_cfg.get("environment_file", ""))
            env_files_list = [single_env_file] if single_env_file else []
        else:
            env_files_list = [str(item) for item in env_files_raw if str(item)]
        formatted_env_files = "\n".join(
            [
                item if "(ignore_errors=" in item else (item + " (ignore_errors=no)")
                for item in env_files_list
            ]
        )
        if value_only:
            if prop == "ExecStart":
                sys.stdout.write(exec_start + "\n")
            elif prop == "WorkingDirectory":
                sys.stdout.write(wd + "\n")
            elif prop == "MainPID":
                sys.stdout.write(str(pid) + "\n")
            elif prop == "Environment":
                sys.stdout.write(inline_env + "\n")
            elif prop == "EnvironmentFiles":
                sys.stdout.write((formatted_env_files + "\n") if formatted_env_files else "\n")
            else:
                sys.stdout.write("\n")
        else:
            sys.stdout.write("MainPID=" + str(pid) + "\n")
            sys.stdout.write("ExecStart=" + exec_start + "\n")
            sys.stdout.write("WorkingDirectory=" + wd + "\n")
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
'''


class _RealTwoProcessTopology:
    """Manages a genuine 2-process non-A1 synthetic topology:
    1. REAL `bun broker.remote-hub.ts` (ephemeral localhost port, real WAL `peers.db`)
    2. REAL `hubbot_wal_worker.py` (ephemeral localhost port, real WAL `hubbot-rust.db`)
    3. REAL process-manager `systemctl` wrapper over live OS PIDs & `/proc` tree.
    """

    def __init__(
        self,
        tmp_dir: Path,
        worker_ignore_sigterm: bool = False,
        worker_stop_wait_sec: float = 5.0,
        worker_stuck_deactivating_on_stop: bool = False,
    ) -> None:
        self.root = tmp_dir
        self.app_dir = tmp_dir / "app"
        self.stage_dir = tmp_dir / "stage"
        self.db_dir = tmp_dir / "dbs"
        self.backup_root = tmp_dir / "backups"
        self.proc_root = tmp_dir / "proc"
        self.bin_dir = tmp_dir / "bin"
        self.state_dir = tmp_dir / "supervisor-state"
        self.attachments_dir = tmp_dir / "attachments"

        for d in (
            self.app_dir,
            self.stage_dir,
            self.db_dir,
            self.backup_root,
            self.proc_root,
            self.bin_dir,
            self.state_dir,
            self.attachments_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        self.broker_service = "peers-broker.service"
        self.worker_service = "peers-hubbot.service"
        self.broker_port = _alloc_ephemeral_port()
        self.worker_port = _alloc_ephemeral_port()
        self.broker_health_url = "http://127.0.0.1:" + str(self.broker_port) + "/health"
        self.worker_health_url = "http://127.0.0.1:" + str(self.worker_port) + "/health"

        # Symlink sibling repo modules/assets into app_dir so REAL broker.remote-hub.ts runs natively
        for entry in REPO_ROOT.iterdir():
            if entry.name in (".git", "broker.remote-hub.ts"):
                continue
            link_dst = self.app_dir / entry.name
            if not link_dst.exists() and not link_dst.is_symlink():
                os.symlink(str(entry), str(link_dst))

        # Copy REAL broker.remote-hub.ts as v1 live file, plus a second real target file
        real_broker_bytes = (REPO_ROOT / "broker.remote-hub.ts").read_bytes()
        self.v1_broker_bytes = real_broker_bytes
        self.v2_broker_bytes = real_broker_bytes + b"\n// real-process-deploy-guard-verified-v2\n"
        self.v1_aux_bytes = b"// real-process aux marker v1\nexport const AUX_VER = 1;\n"
        self.v2_aux_bytes = b"// real-process aux marker v2\nexport const AUX_VER = 2;\n"

        self.dest_broker = self.app_dir / "broker.remote-hub.ts"
        self.dest_aux = self.app_dir / "realproc_aux_marker.ts"
        self.dest_broker.write_bytes(self.v1_broker_bytes)
        self.dest_aux.write_bytes(self.v1_aux_bytes)

        self.src_broker = self.stage_dir / "broker.remote-hub.ts"
        self.src_aux = self.stage_dir / "realproc_aux_marker.ts"
        self.src_broker.write_bytes(self.v2_broker_bytes)
        self.src_aux.write_bytes(self.v2_aux_bytes)

        # Real live DB paths
        self.peers_db = self.db_dir / "peers.db"
        self.hubbot_db = self.db_dir / "hubbot-rust.db"

        # Pre-seed hubbot-rust.db in WAL mode with completed jobs (0 in-flight)
        hconn = sqlite3.connect(str(self.hubbot_db))
        hconn.execute("PRAGMA journal_mode = WAL")
        hconn.execute(
            "CREATE TABLE hubbot_jobs ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, "
            "status TEXT NOT NULL)"
        )
        hconn.execute("INSERT INTO hubbot_jobs (title, status) VALUES ('seed-done', 'completed')")
        hconn.commit()
        hconn.close()

        # Real hub.env and hubbot.env (referenced via systemd EnvironmentFile & backup_extra_files)
        self.hub_env = self.app_dir / "hub.env"
        self.hub_env.write_text(
            "CLAUDE_PEERS_PORT=" + str(self.broker_port) + "\n"
            "CLAUDE_PEERS_HOST=127.0.0.1\n"
            "CLAUDE_PEERS_DB=" + str(self.peers_db) + "\n"
            "HUBBOT_RUNTIME=rust\n"
            "HUBBOT_RUST_URL=http://127.0.0.1:" + str(self.worker_port) + "\n",
            encoding="utf-8",
        )
        self.hubbot_env = self.app_dir / "hubbot.env"
        self.hubbot_env.write_text(
            "HUBBOT_DB_PATH=" + str(self.hubbot_db) + "\n"
            "WORKER_PORT=" + str(self.worker_port) + "\n",
            encoding="utf-8",
        )

        # Write real worker script and real systemctl wrapper
        self.worker_script = self.bin_dir / "hubbot_wal_worker.py"
        self.worker_script.write_text(_HUBBOT_WAL_WORKER_CODE, encoding="utf-8")
        os.chmod(str(self.worker_script), 0o755)

        self.real_systemctl = self.bin_dir / "real_systemctl"
        self.real_systemctl.write_text(_REAL_SYSTEMCTL_CODE, encoding="utf-8")
        os.chmod(str(self.real_systemctl), 0o755)

        self.events_path = tmp_dir / "supervisor_events.jsonl"
        self.systemctl_cfg_path = tmp_dir / "real_systemctl_config.json"

        broker_cmd = [BUN_BIN, "run", "broker.remote-hub.ts"]
        worker_cmd = [sys.executable, str(self.worker_script)]

        self.systemctl_cfg = {
            "state_dir": str(self.state_dir),
            "proc_root": str(self.proc_root),
            "events_path": str(self.events_path),
            "hubbot_db_path": str(self.hubbot_db),
            "fence_service": self.worker_service,
            "services": {
                self.broker_service: {
                    "cmd": broker_cmd,
                    "cwd": str(self.app_dir),
                    "exec_start": (
                        "{ path="
                        + BUN_BIN
                        + " ; argv[]="
                        + BUN_BIN
                        + " run broker.remote-hub.ts ; ignore_errors=no }"
                    ),
                    "environment": "CLAUDE_PEERS_DB=" + str(self.peers_db) + " HUBBOT_RUNTIME=rust",
                    "environment_files": [str(self.hub_env)],
                    "health_url": self.broker_health_url,
                    "stop_wait_sec": 5.0,
                    "start_wait_sec": 12.0,
                    "env": {
                        "CLAUDE_PEERS_PORT": str(self.broker_port),
                        "CLAUDE_PEERS_HOST": "127.0.0.1",
                        "CLAUDE_PEERS_DB": str(self.peers_db),
                        "CLAUDE_PEERS_HUB_TOKEN": "realproc-test-token",
                        "CLAUDE_PEERS_ATTACHMENT_DIR": str(self.attachments_dir),
                        "CLAUDE_PEERS_TELEGRAM_DISABLE_BOOT_POLL": "1",
                        "HUBBOT_RUNTIME": "rust",
                        "HUBBOT_RUST_URL": "http://127.0.0.1:" + str(self.worker_port),
                        "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                        "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                        "CLAUDE_PEERS_WATCHERS_TICK_MS": "0",
                        "PEERS_HUBBOT_PROBE_MS": "0",
                    },
                },
                self.worker_service: {
                    "cmd": worker_cmd,
                    "cwd": str(self.app_dir),
                    "exec_start": (
                        "{ path="
                        + sys.executable
                        + " ; argv[]="
                        + sys.executable
                        + " "
                        + str(self.worker_script)
                        + " ; ignore_errors=no }"
                    ),
                    "environment": "HUBBOT_DB_PATH=" + str(self.hubbot_db),
                    "environment_files": [str(self.hubbot_env)],
                    "health_url": self.worker_health_url,
                    "stop_wait_sec": worker_stop_wait_sec,
                    "stuck_deactivating_on_stop": worker_stuck_deactivating_on_stop,
                    "start_wait_sec": 8.0,
                    "env": {
                        "HUBBOT_DB_PATH": str(self.hubbot_db),
                        "WORKER_PORT": str(self.worker_port),
                        "WORKER_IGNORE_SIGTERM": "1" if worker_ignore_sigterm else "0",
                    },
                },
            },
        }
        self.systemctl_cfg_path.write_text(json.dumps(self.systemctl_cfg, indent=2), encoding="utf-8")

        self.manifest_path = tmp_dir / "deploy-manifest.json"

    def _ctl_env(self) -> Dict[str, str]:
        env = os.environ.copy()
        env["REAL_SYSTEMCTL_CONFIG"] = str(self.systemctl_cfg_path)
        env["A1_DEPLOY_PYTHON"] = sys.executable
        env.pop("A1_DEPLOY_FAULT_INJECT", None)
        return env

    def ctl(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(self.real_systemctl)] + list(args),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            env=self._ctl_env(),
            timeout=20,
        )

    def start_both(self) -> Tuple[int, int]:
        r_worker = self.ctl("start", self.worker_service)
        if r_worker.returncode != 0:
            raise AssertionError("Failed to start real WAL worker: " + r_worker.stderr)
        r_broker = self.ctl("start", self.broker_service)
        if r_broker.returncode != 0:
            broker_log = (self.state_dir / (self.broker_service + ".log")).read_text(
                encoding="utf-8", errors="replace"
            )
            raise AssertionError(
                "Failed to start real bun broker: " + r_broker.stderr + "\nLOG:\n" + broker_log[-1000:]
            )

        worker_pid = self.service_pid(self.worker_service)
        broker_pid = self.service_pid(self.broker_service)
        assert _pid_is_alive(worker_pid)
        assert _pid_is_alive(broker_pid)
        _wait_http_200(self.worker_health_url, timeout=8.0)
        _wait_http_200(self.broker_health_url, timeout=10.0)

        # Write deploy manifest now that REAL broker has initialized real WAL peers.db
        manifest = {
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
                    "src": str(self.src_aux),
                    "dest": str(self.dest_aux),
                    "expected_sha256": _sha256_bytes(self.v2_aux_bytes),
                    "mode": "0644",
                },
            ],
            "exec_check": {
                "service": self.broker_service,
                "expected_executed_path": str(self.dest_broker),
                "expected_sha256": _sha256_bytes(self.v2_broker_bytes),
            },
            "admission_fence": {
                "mode": "quiesce_service",
                "fence_service": self.worker_service,
                "fence_health_url": self.worker_health_url,
                "stop_timeout_seconds": 10.0,
                "start_timeout_seconds": 10.0,
            },
            "backup_extra_files": [str(self.hub_env), str(self.hubbot_env)],
            "hubbot_db_path": str(self.hubbot_db),
            "min_free_bytes": 1024,
            "health_url": self.broker_health_url,
        }
        self.manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return broker_pid, worker_pid

    def service_pid(self, svc: str) -> int:
        res = self.ctl("show", "-p", "MainPID", "--value", svc)
        val = res.stdout.strip()
        return int(val) if val.isdigit() else 0

    def set_worker_next_start_crash(self, enabled: bool) -> None:
        override_path = self.state_dir / (self.worker_service + ".env_override.json")
        override_path.write_text(
            json.dumps({"WORKER_CRASH_ON_START": "1" if enabled else "0"}),
            encoding="utf-8",
        )

    def set_worker_next_start_health_status(self, status_code: int) -> None:
        override_path = self.state_dir / (self.worker_service + ".env_override.json")
        override_path.write_text(
            json.dumps({"WORKER_HEALTH_STATUS": str(status_code)}),
            encoding="utf-8",
        )

    def supervisor_events(self) -> List[Dict[str, Any]]:
        if not self.events_path.is_file():
            return []
        out: List[Dict[str, Any]] = []
        for line in self.events_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(json.loads(line))
        return out

    def deploy_cmd(self, extra_args: Optional[List[str]] = None) -> List[str]:
        cmd = [
            str(WRAPPER_SCRIPT),
            "--manifest",
            str(self.manifest_path),
            "--backup-root",
            str(self.backup_root),
            "--systemctl-bin",
            str(self.real_systemctl),
            "--proc-root",
            str(self.proc_root),
            "--health-retries",
            "5",
            "--health-retry-delay",
            "0.2",
        ]
        if extra_args:
            cmd.extend(extra_args)
        return cmd

    def run_deploy_sync(
        self,
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> Tuple[int, Dict[str, Any], str]:
        env = self._ctl_env()
        if env_overrides:
            env.update(env_overrides)
        proc = subprocess.run(
            self.deploy_cmd(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            env=env,
            timeout=45,
        )
        report = json.loads(proc.stdout)
        return proc.returncode, report, proc.stderr

    def spawn_deploy_async(
        self,
        env_overrides: Optional[Dict[str, str]] = None,
    ) -> subprocess.Popen:
        env = self._ctl_env()
        if env_overrides:
            env.update(env_overrides)
        return subprocess.Popen(
            self.deploy_cmd(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            env=env,
        )

    def cleanup_all_processes(self) -> None:
        for svc in (self.worker_service, self.broker_service):
            pid_file = self.state_dir / (svc + ".pid")
            pid = 0
            if pid_file.is_file():
                try:
                    pid = int(pid_file.read_text(encoding="utf-8").strip())
                except ValueError:
                    pid = 0
            if pid > 0 and _pid_is_alive(pid):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and _pid_is_alive(pid):
                    time.sleep(0.05)
                if _pid_is_alive(pid):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                    time.sleep(0.1)


@unittest.skipUnless(bool(BUN_BIN), "bun runtime is required for real-process broker verification")
class TestA1DeployGuardRealProcess(unittest.TestCase):
    def test_1_real_bun_broker_and_real_wal_worker_happy_path_zero_deadlock(self) -> None:
        """Real bun broker.remote-hub.ts + real WAL hubbot-rust.db worker E2E with zero-deadlock proof."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(Path(td))
            try:
                broker_pid_before, worker_pid_before = topo.start_both()

                # Confirm real WAL worker is actively committing heartbeats before deploy
                hb_before_resp = _wait_http_200(topo.worker_health_url)
                hb_before = int(hb_before_resp["heartbeats"])
                time.sleep(0.25)
                hb_after_wait = int(_wait_http_200(topo.worker_health_url)["heartbeats"])
                self.assertGreater(hb_after_wait, hb_before)

                # Confirm real bun broker is serving /health and created real WAL peers.db
                broker_health_v1 = _wait_http_200(topo.broker_health_url)
                self.assertEqual(broker_health_v1.get("status"), "ok")
                self.assertIn("broker.remote-hub.ts", _ps_args(broker_pid_before))

                # Seed a waiting hubbot_jobs row to verify continuity snapshot across live real-process deploy
                wconn = sqlite3.connect(str(topo.hubbot_db), timeout=5.0)
                try:
                    wconn.execute(
                        "INSERT INTO hubbot_jobs (id, title, status) VALUES (77, 'realproc-waiting', 'waiting')"
                    )
                    wconn.commit()
                finally:
                    wconn.close()

                # Run scripts/a1_safe_deploy.sh end-to-end against real 2-process topology
                rc, report, stderr = topo.run_deploy_sync()
                self.assertEqual(rc, 0, "Deploy failed: " + json.dumps(report) + "\nSTDERR: " + stderr)
                self.assertTrue(report["ok"])
                self.assertEqual(report["files_replaced"], 2)
                self.assertEqual(report["files_rolled_back"], 0)
                self.assertEqual(report["restarts_invoked"], 1)
                self.assertTrue(report["target_service_restarted"])
                self.assertEqual(report["fence_initial_state"], "active")
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertTrue(report["fence_recovery_ok"])
                self.assertTrue(report["fence_readiness_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertFalse(report["manual_action_required"])
                self.assertIsNone(report["interrupted_by_signal"])
                self.assertEqual(
                    report["resolved_live_db_identities"]["fence_service"]["env_var"],
                    "HUBBOT_DB_PATH",
                )
                self.assertEqual(
                    report["resolved_live_db_identities"]["target_service"]["env_var"],
                    "CLAUDE_PEERS_DB",
                )
                self.assertEqual(
                    report["pre_deploy_target_file_hashes"],
                    {
                        os.path.realpath(str(topo.dest_broker)): _sha256_bytes(topo.v1_broker_bytes),
                        os.path.realpath(str(topo.dest_aux)): _sha256_bytes(topo.v1_aux_bytes),
                    },
                )
                self.assertEqual(
                    report["hubbot_continuity_pre"]["waiting_jobs"],
                    [{"id": 77, "status": "waiting"}],
                )
                self.assertEqual(
                    report["hubbot_continuity_post"]["waiting_jobs"],
                    [{"id": 77, "status": "waiting"}],
                )
                self.assertEqual(
                    report["hubbot_continuity_pre"]["pending_report_inbox"],
                    {"table_present": False},
                )
                self.assertTrue(report["waiting_jobs_preserved"])
                self.assertTrue(report["admission_fence"]["health_verified_under_fence"])
                self.assertEqual(
                    report["admission_fence"]["fence_health_url"], topo.worker_health_url
                )
                self.assertEqual(
                    report["admission_fence"]["fence_health_result"]["status"], 200
                )
                self.assertTrue(report["admission_fence"]["db_lock_released"])

                # ZERO-DEADLOCK & WRITE-FENCE PROOF:
                # Supervisor probed hubbot-rust.db AND worker state AT THE EXACT MOMENT the real new bun broker
                # restarted AND served HTTP 200 /health -> out-of-band writer hit SQLITE_BUSY & worker was strictly inactive!
                restart_events = [
                    ev for ev in topo.supervisor_events()
                    if ev.get("cmd") == "restart" and ev.get("service") == topo.broker_service
                ]
                self.assertEqual(len(restart_events), 1)
                self.assertTrue(
                    restart_events[0]["hubbot_db_locked_during_broker_restart_and_health"],
                    "Expected BEGIN IMMEDIATE lock on hubbot-rust.db to be actively held during real bun broker restart & /health!",
                )
                self.assertEqual(
                    restart_events[0]["worker_state_during_broker_restart"],
                    "inactive",
                )

                # Verify REAL new broker PID, executed script SHA-256, and live /health 200 OK
                broker_pid_after = topo.service_pid(topo.broker_service)
                self.assertNotEqual(broker_pid_after, broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_after))
                self.assertFalse(_pid_is_alive(broker_pid_before))
                self.assertEqual(report["post_verify"]["main_pid"], broker_pid_after)
                self.assertEqual(
                    report["post_verify"]["actual_executed_sha256"],
                    _sha256_bytes(topo.v2_broker_bytes),
                )
                self.assertIn("broker.remote-hub.ts", _ps_args(broker_pid_after))
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v2_broker_bytes)
                self.assertEqual(topo.dest_aux.read_bytes(), topo.v2_aux_bytes)

                # Verify REAL worker restarted cleanly (new PID), lock released BEFORE worker start, WAL writes resumed
                worker_start_events = [
                    ev for ev in topo.supervisor_events()
                    if ev.get("cmd") == "start" and ev.get("service") == topo.worker_service
                ]
                self.assertEqual(len(worker_start_events), 2)
                self.assertFalse(
                    worker_start_events[-1]["hubbot_db_locked_now"],
                    "Expected BEGIN IMMEDIATE lock to be released BEFORE worker recovery start!",
                )
                worker_pid_after = topo.service_pid(topo.worker_service)
                self.assertNotEqual(worker_pid_after, worker_pid_before)
                self.assertTrue(_pid_is_alive(worker_pid_after))
                self.assertFalse(_pid_is_alive(worker_pid_before))
                self.assertFalse(_probe_sqlite_write_locked(topo.hubbot_db))
                hb_post_1 = int(_wait_http_200(topo.worker_health_url)["heartbeats"])
                time.sleep(0.25)
                hb_post_2 = int(_wait_http_200(topo.worker_health_url)["heartbeats"])
                self.assertGreater(hb_post_2, hb_post_1)

                # Verify BOTH live DBs have 0 corruption
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                topo.cleanup_all_processes()

    def test_2_real_fence_service_stop_failure_worker_ignores_sigterm(self) -> None:
        """Real worker ignores SIGTERM -> supervisor stop fails -> fail-closed, 0 mutations, broker untouched."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(
                Path(td),
                worker_ignore_sigterm=True,
                worker_stop_wait_sec=0.6,
            )
            try:
                broker_pid_before, worker_pid_before = topo.start_both()

                rc, report, _ = topo.run_deploy_sync()
                self.assertEqual(rc, 21)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "admission_fence")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertFalse(report["target_service_restarted"])
                self.assertTrue(bool(report["fence_stop_error"]))
                self.assertEqual(report["fence_service_final_state"], "active")

                # Live bun broker completely untouched (exact same PID, v1 bytes, healthy)
                self.assertEqual(topo.service_pid(topo.broker_service), broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_before))
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v1_broker_bytes)
                self.assertEqual(topo.dest_aux.read_bytes(), topo.v1_aux_bytes)
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")

                # Stuck worker still alive at original PID; live DBs intact
                self.assertEqual(topo.service_pid(topo.worker_service), worker_pid_before)
                self.assertTrue(_pid_is_alive(worker_pid_before))
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                topo.cleanup_all_processes()

    def test_3a_real_fence_service_start_recovery_failure_after_abort(self) -> None:
        """Stage 3 abort + worker crashes on recovery start -> preserves nonzero rc, fence_recovery_ok=false, manual_action_required=true."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(Path(td))
            try:
                broker_pid_before, worker_pid_before = topo.start_both()
                # Next start of worker will crash immediately with exit 1
                topo.set_worker_next_start_crash(True)

                rc, report, _ = topo.run_deploy_sync(
                    env_overrides={"A1_DEPLOY_FAULT_INJECT": "corrupt_backup_before_restore_open"}
                )
                self.assertEqual(rc, 31)
                self.assertNotEqual(rc, 0)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "restore_open")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertFalse(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertFalse(report["fence_recovery_ok"])
                self.assertTrue(bool(report["fence_recovery_error"]))
                self.assertEqual(report["fence_service_final_state"], "failed")
                self.assertTrue(report["manual_action_required"])
                self.assertTrue(report["admission_fence"]["db_lock_released"])

                # Real broker untouched (same PID, v1 bytes, healthy)
                self.assertEqual(topo.service_pid(topo.broker_service), broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_before))
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v1_broker_bytes)
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")

                # Worker stopped & failed to restart; BEGIN IMMEDIATE lock cleanly released & DBs intact
                self.assertFalse(_pid_is_alive(worker_pid_before))
                self.assertFalse(_probe_sqlite_write_locked(topo.hubbot_db))
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                topo.cleanup_all_processes()

    def test_3b_real_fence_service_start_recovery_failure_after_broker_restart(self) -> None:
        """Broker deploys & passes /health, then worker crashes on recovery start -> NEVER rc=0 (exits 55), manual_action_required=true."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(Path(td))
            try:
                broker_pid_before, worker_pid_before = topo.start_both()
                # Next start of worker (during post-deploy recovery) will crash with exit 1
                topo.set_worker_next_start_crash(True)

                rc, report, _ = topo.run_deploy_sync()
                self.assertEqual(rc, 55)
                self.assertNotEqual(rc, 0)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "fence_recovery")
                self.assertEqual(report["files_replaced"], 2)
                self.assertEqual(report["restarts_invoked"], 1)
                self.assertTrue(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertFalse(report["fence_recovery_ok"])
                self.assertTrue(bool(report["fence_recovery_error"]))
                self.assertEqual(report["fence_service_final_state"], "failed")
                self.assertTrue(report["manual_action_required"])
                self.assertTrue(report["admission_fence"]["db_lock_released"])

                # Broker restarted to v2 cleanly and serves /health 200 OK
                broker_pid_after = topo.service_pid(topo.broker_service)
                self.assertNotEqual(broker_pid_after, broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_after))
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v2_broker_bytes)
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")

                # Worker failed recovery; BEGIN IMMEDIATE lock cleanly released & live DBs intact
                self.assertFalse(_pid_is_alive(worker_pid_before))
                self.assertFalse(_probe_sqlite_write_locked(topo.hubbot_db))
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                topo.cleanup_all_processes()

    def test_4_real_mid_deploy_sigterm_in_stage3_backup(self) -> None:
        """Real os.kill(pid, SIGTERM) during Stage 3 backup -> releases lock, restarts worker, leaves broker untouched."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(Path(td))
            deploy_proc: Optional[subprocess.Popen] = None
            try:
                broker_pid_before, worker_pid_before = topo.start_both()
                ready_file = Path(td) / "stage3_ready.json"

                deploy_proc = topo.spawn_deploy_async(
                    env_overrides={
                        "A1_DEPLOY_FAULT_INJECT": "pause_in_stage3_until_signal:" + str(ready_file),
                    }
                )
                ready_data = _wait_file_json(ready_file, timeout=15.0)
                self.assertEqual(ready_data["stage"], "backup_and_verify")
                # Confirm a1_safe_deploy.sh used `exec` so PID matches python process directly
                self.assertEqual(int(ready_data["pid"]), deploy_proc.pid)

                # Prove LIVE while paused in Stage 3: worker is stopped AND BEGIN IMMEDIATE is held!
                self.assertFalse(_pid_is_alive(worker_pid_before))
                self.assertTrue(
                    _probe_sqlite_write_locked(topo.hubbot_db),
                    "Expected hubbot-rust.db BEGIN IMMEDIATE lock to be held during Stage 3",
                )

                # Send REAL OS SIGTERM to the running deploy process!
                os.kill(deploy_proc.pid, signal.SIGTERM)
                stdout_text, stderr_text = deploy_proc.communicate(timeout=20)
                rc = deploy_proc.returncode
                deploy_proc = None

                report = json.loads(stdout_text)
                self.assertEqual(rc, 143, "Expected exit 143 on SIGTERM; stderr=" + stderr_text)
                self.assertFalse(report["ok"])
                self.assertEqual(report["interrupted_by_signal"], "SIGTERM")
                self.assertEqual(report["failed_stage"], "backup_and_verify")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["files_rolled_back"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertFalse(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertTrue(report["fence_recovery_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertFalse(report["manual_action_required"])
                self.assertTrue(report["admission_fence"]["db_lock_released"])

                # SQLite lock released IMMEDIATELY -> subsequent real write to hubbot-rust.db succeeds!
                wconn = sqlite3.connect(str(topo.hubbot_db), timeout=1.0)
                try:
                    wconn.execute(
                        "INSERT INTO hubbot_jobs (title, status) VALUES ('post-sigterm-write-ok', 'completed')"
                    )
                    wconn.commit()
                    self.assertEqual(
                        [r[0] for r in wconn.execute("PRAGMA integrity_check").fetchall()],
                        ["ok"],
                    )
                finally:
                    wconn.close()

                # Real worker was cleanly restarted with a NEW live PID and serves /health 200 OK
                worker_pid_after = topo.service_pid(topo.worker_service)
                self.assertNotEqual(worker_pid_after, worker_pid_before)
                self.assertTrue(_pid_is_alive(worker_pid_after))
                self.assertTrue(_wait_http_200(topo.worker_health_url).get("ok"))

                # Real bun broker completely untouched (original PID, v1 bytes, /health 200 OK)
                self.assertEqual(topo.service_pid(topo.broker_service), broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_before))
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v1_broker_bytes)
                self.assertEqual(topo.dest_aux.read_bytes(), topo.v1_aux_bytes)
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")
            finally:
                if deploy_proc is not None and deploy_proc.poll() is None:
                    deploy_proc.kill()
                    deploy_proc.wait()
                topo.cleanup_all_processes()

    def test_5_real_mid_deploy_sigterm_in_stage4_mid_swap_rolls_back_code_only(self) -> None:
        """Real os.kill(pid, SIGTERM) mid-Stage-4 swap -> rolls back swapped code file (0 DB restore), restarts worker, 0 broker restarts."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(Path(td))
            deploy_proc: Optional[subprocess.Popen] = None
            try:
                broker_pid_before, worker_pid_before = topo.start_both()
                ready_file = Path(td) / "stage4_mid_swap_ready.json"

                deploy_proc = topo.spawn_deploy_async(
                    env_overrides={
                        "A1_DEPLOY_FAULT_INJECT": "pause_in_stage4_mid_swap_until_signal:" + str(ready_file),
                    }
                )
                ready_data = _wait_file_json(ready_file, timeout=15.0)
                self.assertEqual(ready_data["stage"], "apply_files")
                self.assertEqual(int(ready_data["before_index"]), 1)
                # Confirm file 0 was already replaced on disk before SIGTERM arrives
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v2_broker_bytes)
                self.assertEqual(topo.dest_aux.read_bytes(), topo.v1_aux_bytes)

                # Send REAL OS SIGTERM mid-swap!
                os.kill(deploy_proc.pid, signal.SIGTERM)
                stdout_text, stderr_text = deploy_proc.communicate(timeout=20)
                rc = deploy_proc.returncode
                deploy_proc = None

                report = json.loads(stdout_text)
                self.assertEqual(rc, 143, "Expected exit 143 on SIGTERM; stderr=" + stderr_text)
                self.assertFalse(report["ok"])
                self.assertEqual(report["interrupted_by_signal"], "SIGTERM")
                self.assertEqual(report["failed_stage"], "apply_files")
                self.assertEqual(report["files_replaced"], 1)
                self.assertEqual(report["files_rolled_back"], 1)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertFalse(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertTrue(report["fence_recovery_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertFalse(report["manual_action_required"])
                self.assertTrue(report["admission_fence"]["db_lock_released"])
                self.assertTrue(report["details"]["rollback_succeeded"])
                self.assertEqual(report["details"]["databases_touched"], [])

                # File 0 MUST be rolled back to exact v1 bytes; file 1 untouched at v1 bytes
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v1_broker_bytes)
                self.assertEqual(topo.dest_aux.read_bytes(), topo.v1_aux_bytes)

                # Real bun broker NEVER restarted (exact original PID alive & healthy)
                self.assertEqual(topo.service_pid(topo.broker_service), broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_before))
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")

                # Real worker restarted cleanly & SQLite lock released
                worker_pid_after = topo.service_pid(topo.worker_service)
                self.assertNotEqual(worker_pid_after, worker_pid_before)
                self.assertTrue(_pid_is_alive(worker_pid_after))
                self.assertFalse(_probe_sqlite_write_locked(topo.hubbot_db))
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                if deploy_proc is not None and deploy_proc.poll() is None:
                    deploy_proc.kill()
                    deploy_proc.wait()
                topo.cleanup_all_processes()

    def test_6_real_worker_stuck_deactivating_after_stop_fails_closed(self) -> None:
        """Real worker stays in 'deactivating' after stop returns 0 -> fail closed (rc=21, 0 replaced, 0 restarts)."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(
                Path(td),
                worker_ignore_sigterm=True,
                worker_stop_wait_sec=0.4,
                worker_stuck_deactivating_on_stop=True,
            )
            try:
                broker_pid_before, worker_pid_before = topo.start_both()

                rc, report, _ = topo.run_deploy_sync()
                self.assertEqual(rc, 21)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "admission_fence")
                self.assertEqual(report["files_replaced"], 0)
                self.assertEqual(report["restarts_invoked"], 0)
                self.assertFalse(report["target_service_restarted"])
                self.assertEqual(report["fence_initial_state"], "active")
                self.assertEqual(report["details"]["state"], "deactivating")
                self.assertEqual(report["fence_service_final_state"], "deactivating")
                self.assertTrue(report["manual_action_required"])

                # Live bun broker completely untouched (exact original PID, v1 bytes, healthy)
                self.assertEqual(topo.service_pid(topo.broker_service), broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_before))
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v1_broker_bytes)
                self.assertEqual(topo.dest_aux.read_bytes(), topo.v1_aux_bytes)
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")

                # Worker process still alive in deactivating state; DBs untouched & intact
                self.assertTrue(_pid_is_alive(worker_pid_before))
                self.assertFalse(_probe_sqlite_write_locked(topo.hubbot_db))
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                topo.cleanup_all_processes()

    def test_7_real_worker_restarts_active_but_health_503_fails_rc_55(self) -> None:
        """Real worker restarts (is-active=='active') but its /health returns 503 -> rc=55, fence_readiness_ok=false."""
        with tempfile.TemporaryDirectory() as td:
            topo = _RealTwoProcessTopology(Path(td))
            try:
                broker_pid_before, worker_pid_before = topo.start_both()
                # Next start of real worker will bind localhost /health and return genuine HTTP 503
                topo.set_worker_next_start_health_status(503)

                rc, report, _ = topo.run_deploy_sync()
                self.assertEqual(rc, 55)
                self.assertNotEqual(rc, 0)
                self.assertFalse(report["ok"])
                self.assertEqual(report["failed_stage"], "fence_recovery")
                self.assertEqual(report["files_replaced"], 2)
                self.assertEqual(report["restarts_invoked"], 1)
                self.assertTrue(report["target_service_restarted"])
                self.assertTrue(report["fence_recovery_attempted"])
                self.assertFalse(report["fence_recovery_ok"])
                self.assertFalse(report["fence_readiness_ok"])
                self.assertEqual(report["fence_service_final_state"], "active")
                self.assertTrue(report["manual_action_required"])
                self.assertTrue(report["admission_fence"]["db_lock_released"])
                self.assertEqual(
                    report["admission_fence"]["fence_health_result"]["last_status"], 503
                )

                # Real bun broker deployed cleanly to v2 and serves /health 200 OK
                broker_pid_after = topo.service_pid(topo.broker_service)
                self.assertNotEqual(broker_pid_after, broker_pid_before)
                self.assertTrue(_pid_is_alive(broker_pid_after))
                self.assertEqual(topo.dest_broker.read_bytes(), topo.v2_broker_bytes)
                self.assertEqual(_wait_http_200(topo.broker_health_url).get("status"), "ok")

                # Real worker restarted with new live OS PID (is-active=='active') yet serves HTTP 503!
                worker_pid_after = topo.service_pid(topo.worker_service)
                self.assertNotEqual(worker_pid_after, worker_pid_before)
                self.assertTrue(_pid_is_alive(worker_pid_after))
                with self.assertRaises(urllib.error.HTTPError) as http_ctx:
                    urllib.request.urlopen(topo.worker_health_url, timeout=2.0)
                self.assertEqual(int(http_ctx.exception.code), 503)

                # BEGIN IMMEDIATE lock cleanly released & live DBs intact
                self.assertFalse(_probe_sqlite_write_locked(topo.hubbot_db))
                for db_path in (topo.peers_db, topo.hubbot_db):
                    chk = sqlite3.connect(str(db_path))
                    try:
                        self.assertEqual(
                            [r[0] for r in chk.execute("PRAGMA integrity_check").fetchall()],
                            ["ok"],
                        )
                    finally:
                        chk.close()
            finally:
                topo.cleanup_all_processes()


if __name__ == "__main__":
    unittest.main()
