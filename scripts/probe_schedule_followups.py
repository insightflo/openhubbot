#!/usr/bin/env python3
"""Probe only: which slots would the follow-up look have registered at a past moment?

  python3 probe_schedule_followups.py --bin <peers-hubbot> --prod-db <peers.db> --at 2026-12-26T10:19:00.000Z \
      --zone Asia/Seoul --bots all --reps 1 --out result.json

Reads the production DB read-only, works on a throwaway copy, talks only to the LLM provider.
"""
import argparse, concurrent.futures as cf, json, os, secrets, socket, sqlite3, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path

ap = argparse.ArgumentParser()
for name in ("--bin", "--prod-db", "--at", "--zone", "--bots", "--out"):
    ap.add_argument(name, required=True)
ap.add_argument("--reps", type=int, default=1)
ap.add_argument("--config")
args = ap.parse_args()
HERE = Path(__file__).resolve().parent
token = secrets.token_hex(16)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
with tempfile.TemporaryDirectory(prefix="probe-followups-") as tmp:
    root = Path(tmp); os.chmod(root, 0o700)
    if args.config:
        config = json.loads(Path(args.config).read_text())
    else:
        sys.path.insert(0, str(HERE)); import hubbot_rsi_suite as rsi
        config = rsi.read_prod_hubbot_config(args.prod_db)
    (root / "config.json").write_text(json.dumps(config))
    src = sqlite3.connect(f"file:{args.prod_db}?mode=ro", uri=True)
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

        def one(rep, group):
            copy = root / f"copy{rep}.db"
            with sqlite3.connect(copy) as dst:
                src_local = sqlite3.connect(f"file:{args.prod_db}?mode=ro", uri=True); src_local.backup(dst); src_local.close()
            run = subprocess.run(["bun", str(HERE / "probe_schedule_followups.ts"), str(copy), f"http://127.0.0.1:{port}",
                                  str(root / "config.json"), args.at, args.zone, group], env=env, capture_output=True, text=True, timeout=900)
            return json.loads(run.stdout) if run.returncode == 0 else {"error": run.stderr[-800:]}

        # Several groups of bots side by side ("a,b;c,d"), each on its own copy.
        groups = args.bots.split(";")
        with cf.ThreadPoolExecutor(3) as pool:
            results = list(pool.map(one, range(args.reps * len(groups)), groups * args.reps))
    finally:
        engine.terminate(); engine.wait(timeout=10)
Path(args.out).write_text(json.dumps(results, ensure_ascii=False, indent=1))
print("done", [len(r) if isinstance(r, list) else r for r in results])
