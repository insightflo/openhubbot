#!/usr/bin/env python3
"""Probe only: what would the organization review have found at past moments?

  python3 scripts/probe_org_review.py --bin <peers-hubbot> --prod-db <peers.db> --zone Asia/Seoul \
      --at 2026-12-26T01:00:00.000Z,2026-12-26T09:30:00.000Z --out result.json

Reads the production DB read-only, works on throwaway copies, talks only to the LLM provider.
"""
import argparse, json, os, secrets, socket, sqlite3, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

ap = argparse.ArgumentParser()
for name in ("--bin", "--prod-db", "--at", "--zone", "--out"):
    ap.add_argument(name, required=True)
ap.add_argument("--config")
args = ap.parse_args()
HERE = Path(__file__).resolve().parent
token = secrets.token_hex(16)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
with tempfile.TemporaryDirectory(prefix="probe-org-review-") as tmp:
    root = Path(tmp); os.chmod(root, 0o700)
    if args.config:
        config = json.loads(Path(args.config).read_text())
    else:
        sys.path.insert(0, str(HERE)); import hubbot_rsi_suite as rsi
        config = rsi.read_prod_hubbot_config(args.prod_db)
    (root / "config.json").write_text(json.dumps(config))
    src = sqlite3.connect(f"file:{args.prod_db}?mode=ro", uri=True)
    with sqlite3.connect(root / "pristine.db") as dst:
        src.backup(dst)
    src.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith("HUBBOT_")}
    env.update(HUBBOT_BIND_ADDR=f"127.0.0.1:{port}", HUBBOT_BROKER_URL="http://127.0.0.1:9", CLAUDE_PEERS_HUB_TOKEN=token,
               HUBBOT_DB_PATH=str(root / "rust.db"), PROBE_TOKEN=token)
    engine = subprocess.Popen([args.bin], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1); break
            except Exception:
                time.sleep(0.1)
        run = subprocess.run(["bun", str(HERE / "probe_org_review.ts"), str(root / "pristine.db"), tmp, f"http://127.0.0.1:{port}",
                              str(root / "config.json"), args.zone, args.at], env=env, stdout=subprocess.PIPE, text=True)
    finally:
        engine.terminate(); engine.wait(timeout=10)
Path(args.out).write_text(run.stdout)
print("exit", run.returncode)
