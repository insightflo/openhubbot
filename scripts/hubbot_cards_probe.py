#!/usr/bin/env python3
"""Which confirm cards of the last days would not come any more once HubBot knows
the person again. Real model, both databases read only, nothing is sent.

  python3 hubbot_cards_probe.py --prod-db peers.db --hubbot-db hubbot-rust.db \\
      --since 2026-12-26T22:46:00Z --out cards.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET = re.compile(r"(sk-|hf_|ghp_|xox|AIza|eyJ)[A-Za-z0-9_\-\.]{8,}|[A-Za-z0-9_\-]{40,}")


def read_only(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--prod-db", required=True)
    p.add_argument("--hubbot-db", required=True)
    p.add_argument("--since", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    sys.path.insert(0, str(ROOT / "scripts"))
    import hubbot_rsi_suite as rsi

    config = rsi.read_prod_hubbot_config(args.prod_db)
    config.pop("oauth_refresh_token", None)  # refreshing here could rotate production's
    hub = read_only(args.prod_db)
    keep = ("id", "alias", "role", "kind", "status", "host_id", "agent_id")
    columns = {row["name"] for row in hub.execute("PRAGMA table_info(peers)")}
    peers = [{k: row[k] for k in keep if k in columns and row[k] is not None} for row in hub.execute("SELECT * FROM peers")]
    # HubBot names a bot by what its host calls it, as the hub's own peer list does.
    names = {(row["host_id"], row["agent_id"]): row["name"] for row in hub.execute("SELECT host_id, agent_id, name FROM host_agents")}
    for peer in peers:
        name = names.get((peer.get("host_id"), peer.get("agent_id")))
        if name:
            peer["agent_name"] = peer["display_name"] = name
    tasks = []
    for row in hub.execute("SELECT * FROM tasks"):
        row = dict(row)
        tasks.append({"id": row["id"], "title": row["title"], "description": row.get("description") or "", "status": row["status"],
                      "assignees": json.loads(row.get("assignees_json") or "[]"), "auto_created": bool(row.get("auto_created"))})
    since = int(datetime.fromisoformat(args.since.replace("Z", "+00:00")).timestamp() * 1000)
    cards = [{"id": row["id"], "decided": row["approval_id"] is not None, "batch": json.loads(row["payload_json"]), "state": row["state"]}
             for row in read_only(args.hubbot_db).execute("SELECT * FROM hubbot_confirm_cards WHERE created_at_ms >= ? ORDER BY created_at_ms", (since,))]
    with tempfile.TemporaryDirectory() as tmp:
        source, result = Path(tmp) / "in.json", Path(tmp) / "out.json"
        source.touch(mode=0o600)
        source.write_text(json.dumps({"config": config, "peers": peers, "tasks": tasks, "cards": cards}, ensure_ascii=False))
        done = subprocess.run(["cargo", "test", "-p", "hubbot-rig", "--lib", "probe_cards", "--", "--ignored"],
                              cwd=ROOT / "services/hubbot-rust", capture_output=True, text=True,
                              env={**os.environ, "PROBE_IN": str(source), "PROBE_OUT": str(result)})
        if not result.exists():
            raise SystemExit(SECRET.sub("[masked]", done.stdout[-1500:] + done.stderr[-1500:]))
        rows = json.loads(result.read_text())
    state = {card["id"]: (card["state"], card["decided"]) for card in cards}
    by_card: dict[str, list[dict]] = {}
    for row in rows:
        row["summary"] = SECRET.sub("[masked]", re.sub(r"\s+", " ", row.get("summary") or ""))[:260]
        row["state"], row["decided"] = state[row["id"]]
        by_card.setdefault(row["id"], []).append(row)
    summary = {
        "cards": len(cards), "acts": len(rows), "acts_that_go": sum(bool(r.get("goes")) for r in rows),
        "cards_that_would_not_come": sum(all(r.get("goes") for r in acts) for acts in by_card.values()),
        "errors": [r["error"] for r in rows if r.get("error")],
        "too_slow": sum(r.get("ms", 0) >= 74_000 for r in rows),
        "goes": [[r["tool"], r["summary"]] for r in rows if r.get("goes")],
        "why_asked": {w: sum(r.get("why") == w for r in rows) for w in sorted({r.get("why") or "" for r in rows} - {""})},
        "asks": [[r["tool"], r["way"], r["why"], SECRET.sub("[masked]", r.get("order") or "")[:120], r["decided"], r["ms"], r["summary"]] for r in rows if not r.get("goes") and not r.get("error")],
    }
    Path(args.out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
