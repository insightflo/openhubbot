#!/usr/bin/env python3
"""Which approvals of the last days the new comparison would call the same.
Real model, database read only, nothing is sent or changed.

  python3 scripts/same_requests_probe.py --prod-db peers.db --since 2026-12-15T00:00:00Z --rounds 2 --only 30,45,52,63 --out same.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET = re.compile(r"(sk-|hf_|ghp_|xox|AIza|eyJ)[A-Za-z0-9_\-\.]{8,}|[A-Za-z0-9_\-]{40,}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--prod-db", required=True)
    p.add_argument("--since", required=True)
    p.add_argument("--rounds", type=int, default=2)
    p.add_argument("--only", help="newer approvals to compare, like 30,52")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    sys.path.insert(0, str(ROOT / "scripts"))
    import hubbot_rsi_suite as rsi

    config = rsi.read_prod_hubbot_config(args.prod_db)
    config.pop("oauth_refresh_token", None)  # refreshing here could rotate production's
    cases = json.loads(subprocess.run(
        ["bun", str(ROOT / "scripts/same_requests_cases.ts"), str(Path(args.prod_db).resolve()), args.since],
        check=True, capture_output=True, text=True).stdout)
    if args.only:
        wanted = {int(number) for number in args.only.split(",")}
        cases = [case for case in cases if case["new"]["id"] in wanted]
    with tempfile.TemporaryDirectory() as tmp:
        source, result = Path(tmp) / "in.json", Path(tmp) / "out.json"
        source.touch(mode=0o600)
        source.write_text(json.dumps({"config": config, "cases": cases * args.rounds}, ensure_ascii=False))
        done = subprocess.run(["cargo", "test", "-p", "hubbot-rig", "--lib", "probe_same", "--", "--ignored"],
                              cwd=ROOT / "services/hubbot-rust", capture_output=True, text=True,
                              env={**os.environ, "PROBE_IN": str(source), "PROBE_OUT": str(result), "PROBE_ROWS": str(Path(tmp) / "rows")})
        if not result.exists():
            raise SystemExit(SECRET.sub("[masked]", done.stdout[-1500:] + done.stderr[-1500:]))
        answers = json.loads(result.read_text())
        rows = [json.loads(SECRET.sub("[masked]", line)) for line in (Path(tmp) / "rows").read_text().splitlines()] if (Path(tmp) / "rows").exists() else []
    titles = {fact["id"]: fact["title"][:90] for case in cases for fact in (case["new"], *case["others"])}
    votes: dict[tuple[int, int], int] = {}
    for answer in answers:
        for other in answer.get("same") or []:
            votes[(other, answer["id"])] = votes.get((other, answer["id"]), 0) + 1
    summary = {
        "approvals_compared": len(cases), "pairs_compared": sum(len(case["others"]) for case in cases),
        "kept_apart_without_model": sum(case["kept_apart"] for case in cases), "rounds": args.rounds,
        "errors": sorted({answer["error"] for answer in answers if answer.get("error")}), "failed": sum(not answer["ok"] for answer in answers),
        "seconds_median_max": [sorted(a["ms"] for a in answers)[len(answers) // 2] / 1000, max(a["ms"] for a in answers) / 1000] if answers else [],
        # Each reading: "id" is the request the new one was held against (the second reading goes the other way round).
        "readings": rows if len(cases) <= 4 else [row for row in rows if [row.get(k) for k in ("act", "target", "terms", "choices")].count(True) >= 3],
        "same": [{"older": a, "newer": b, "rounds": n, "older_title": titles[a], "newer_title": titles[b]} for (a, b), n in sorted(votes.items())],
    }
    Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
