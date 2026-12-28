#!/usr/bin/env python3
"""Probe only: today's organization review against HubBot reading for itself, at past moments.

  python3 scripts/probe_cases.py --bin <peers-hubbot> --prod-db <peers.db for the LLM config> --zone Asia/Seoul --out <dir> \
      --snap 2026-12-27T18:05:00.000Z=/path/backup.db [--snap ...] [--variants T,B,N] [--jobs 2]

Backups and the production DB are opened read-only; work happens on throwaway copies.
Talks only to the LLM provider. A finished result file is not run again.
"""
import argparse, json, os, secrets, socket, sqlite3, subprocess, sys, tempfile, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ap = argparse.ArgumentParser()
for name in ("--bin", "--prod-db", "--zone", "--out"):
    ap.add_argument(name, required=True)
ap.add_argument("--snap", action="append", required=True)
ap.add_argument("--variants", default="T,B,N")
ap.add_argument("--jobs", type=int, default=2)
ap.add_argument("--config")
ap.add_argument("--keys", default="", help="cases to follow with variant F, comma separated")
args = ap.parse_args()
HERE = Path(__file__).resolve().parent
OUT = Path(args.out); OUT.mkdir(parents=True, exist_ok=True)
token = secrets.token_hex(16)
with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]


def copy(source: str, target: Path) -> None:
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    with sqlite3.connect(target) as dst:
        src.backup(dst)
    src.close()


with tempfile.TemporaryDirectory(prefix="probe-cases-") as tmp:
    root = Path(tmp); os.chmod(root, 0o700)
    if args.config:
        config = json.loads(Path(args.config).read_text())
    else:
        sys.path.insert(0, str(HERE)); import hubbot_rsi_suite as rsi
        config = rsi.read_prod_hubbot_config(args.prod_db)
    (root / "config.json").write_text(json.dumps(config))
    env = {k: v for k, v in os.environ.items() if not k.startswith("HUBBOT_")}
    env.update(HUBBOT_BIND_ADDR=f"127.0.0.1:{port}", HUBBOT_BROKER_URL="http://127.0.0.1:9", CLAUDE_PEERS_HUB_TOKEN=token,
               HUBBOT_DB_PATH=str(root / "rust.db"), PROBE_TOKEN=token)
    engine = subprocess.Popen([args.bin], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def follow(snaps: list[tuple[str, str]]) -> None:
        before = None
        for at, source in snaps:
            name = at.replace(":", "").replace("-", "")[:13]
            result = OUT / f"{name}-F.json"
            path = root / f"{name}-F.db"
            copy(source, path)
            run = subprocess.run(["bun", str(HERE / "probe_cases.ts"), str(path), f"http://127.0.0.1:{port}", str(root / "config.json"), args.zone, at, "F", str(result)],
                                 env={**env, "PROBE_KEYS": args.keys, **({"PROBE_BEFORE": str(before)} if before else {})})
            path.unlink()
            print(name, "F", "exit", run.returncode, flush=True)
            before = result

    def moment(job: tuple[str, str, list[str]]) -> None:
        at, source, variants = job
        name = at.replace(":", "").replace("-", "")[:13]
        for variant in variants:
            result = OUT / f"{name}-{variant}.json"
            if result.exists():
                continue
            path = root / f"{name}-{variant}.db"
            copy(source, path)
            run = subprocess.run(["bun", str(HERE / "probe_cases.ts"), str(path), f"http://127.0.0.1:{port}", str(root / "config.json"), args.zone, at, variant, str(result)],
                                 env={**env, "PROBE_PICKS_FILE": str(OUT / f"{name}-picks.json"), "PROBE_T_FILE": str(OUT / f"{name}-T.json")})
            path.unlink()
            print(name, variant, "exit", run.returncode, flush=True)

    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1); break
            except Exception:
                time.sleep(0.1)
        snaps = [tuple(item.split("=", 1)) for item in args.snap]
        wanted = args.variants.split(",")
        # B and N of a moment share their picks, so they run one after the other. T stands alone.
        jobs = [(at, source, [v]) for at, source in snaps for v in wanted if v in ("A", "R")] + [(at, source, [v for v in ("B", "N") if v in wanted]) for at, source in snaps]
        if "F" in wanted:
            follow(snaps)
        with ThreadPoolExecutor(args.jobs) as pool:
            list(pool.map(moment, [job for job in jobs if job[2]]))
    finally:
        engine.terminate(); engine.wait(timeout=10)
