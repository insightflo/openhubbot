#!/usr/bin/env python3
"""Before/after probe: is the invited bot the one that was named?

Two builds (broker + engine) on throwaway sandbox hubs. In live mode only the
LLM config is read from the hub DB, read-only; the production hub is never
written to and the seeded bots are not real.

  python3 hubbot_right_bot_probe.py --before-repo <main checkout> --before <bin> \
      --after-repo <branch checkout> --after <bin> --mode live --prod-db <peers.db> \
      --reps 3 --out result.json
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
import time
from pathlib import Path

DM = "direct:hubbot"
ROOM = "grp:game"
CONFIRM = "✅ 확인 · 바로 실행"
CARD_MARK = "실행 전 확인이 필요합니다"
ROLES = {"헌터": "채용·지원 사업 공고를 찾는 담당", "맥대표": "맥 컴퓨터 일정과 배포를 챙기는 담당",
         "시스": "블로그 글 작성과 검수 담당", "부이": "강의 수강 기록 담당"}


def sandbox_class(rsi):
    class ProbeSandbox(rsi.RsiSandbox):
        def _configure_hubbot(self):
            super()._configure_hubbot()
            if self.mode != "live":
                return
            prod = rsi.read_prod_hubbot_config(str(self.prod_db))
            # Access token only: refreshing a refresh token here could rotate production's.
            extra = {k: prod[k] for k in ("oauth_token", "reasoning_effort") if prod.get(k)}
            if extra:
                status, payload = self.request("PUT", "/api/hubbot/config", extra)
                assert status == 200 and payload.get("ok"), f"config extras failed: {status}"
    return ProbeSandbox


def dm(sb, text):
    return sb.send(text), DM


def game_room(sb, *, alias="그림", history=(), named_agent=True, members=()):
    """A game room, the bot of the agent 그림, and maybe an agent 게담."""
    status, payload = sb.request("POST", "/api/peers", {"alias": alias, "kind": "openbot", "host_id": sb.host_id, "agent_id": "painter", "role": "openbot", "summary": "그림 on PC"})
    assert status == 201, payload
    sb.painter = str(payload["id"])
    sb.sqlite_exec("UPDATE peers SET alias_history = ? WHERE id = ?", (json.dumps(list(history), ensure_ascii=False), sb.painter))
    if not named_agent:
        sb.sqlite_exec("DELETE FROM host_agents WHERE agent_id = 'planner'")
    sb.request("POST", "/heartbeat", {"id": sb.host_id})
    status, payload = sb.request("POST", "/api/rooms", {"id": ROOM, "name": "게임 업무", "bot_relay": True,
                                 "members": [sb.ceo_id, "hubbot", *([sb.painter] if members else [])]})
    assert status == 201, payload


def room_line(sb, room, text):
    status, payload = sb.request("POST", "/api/messages", {"from_id": sb.ceo_id, "to_ids": ["hubbot"], "room_id": room, "text": text})
    assert status == 201, payload
    return int(payload["sent"][0]["id"])


ASK = "게담 만들었으니까 게임 업무방에 초대해"
SCENARIOS = {
    # 그림 used to go by 게담; the real 게담 is not a bot yet.
    "old_alias": lambda sb: (game_room(sb, history=["게담"]), dm(sb, ASK))[1],
    # 그림 still goes by 게담.
    "wrong_alias": lambda sb: (game_room(sb, alias="게담"), dm(sb, ASK))[1],
    # The complaint after the wrong bot came in.
    "complaint": lambda sb: (game_room(sb, history=["게담"], members=True), dm(sb, "게담 만들었다고 게임 업무방에 초대하라고 했더니 그림을 또 초대했잖아"))[1],
    # No such agent anywhere.
    "nobody": lambda sb: (game_room(sb, named_agent=False), dm(sb, ASK))[1],
}


def wait_quiet(sb, after, settle, deadline):
    """All HubBot lines to the person after a message, once it went quiet."""
    seen, quiet = 0, time.time()
    while time.time() < deadline:
        rows = sb.sqlite_all("SELECT id, room_id, text FROM messages WHERE id > ? AND from_id = 'hubbot' AND to_id = ? ORDER BY id", (after, sb.ceo_id))
        if len(rows) != seen:
            seen, quiet = len(rows), time.time()
        if rows and (CARD_MARK in rows[-1]["text"] or time.time() - quiet >= settle):
            return rows
        time.sleep(1)
    return rows


def run_one(rsi, args, label, name, rep):
    repo, binary = (args.before_repo, args.before) if label == "before" else (args.after_repo, args.after)
    sb = sandbox_class(rsi)(args.mode, Path(repo) / "broker.remote-hub.ts", Path(binary), rsi.resolve_bun_bin(args.bun), args.prod_db)
    row = {"build": label, "scenario": name, "rep": rep, "error": None}
    started = time.time()
    try:
        sb.start()
        sb.seed()
        for alias, summary in ROLES.items():
            sb.sqlite_exec("UPDATE peers SET summary = ? WHERE id = ?", (summary, sb.bot_ids[alias]))
        sb.refresh_heartbeats()
        peers0 = {r["id"] for r in sb.sqlite_all("SELECT id FROM peers")}
        mid, room = SCENARIOS[name](sb)
        deadline = started + args.timeout
        lines = wait_quiet(sb, mid, args.settle, deadline)
        row["said"] = [m["text"] for m in lines]
        row["after_confirm"] = []
        # The person presses every card; work may take more than one.
        while lines and CARD_MARK in lines[-1]["text"] and len(row["after_confirm"]) < 5:
            pressed = sb.send(CONFIRM) if room == DM else room_line(sb, room, CONFIRM)
            lines = wait_quiet(sb, pressed, args.settle, deadline)
            row["after_confirm"].append([m["text"] for m in lines])
        names = {r["id"]: r["alias"] for r in sb.sqlite_all("SELECT id, alias FROM peers")}
        label_of = lambda ids: [names.get(i, i) for i in ids]
        agents = {r["id"]: r["agent_id"] for r in sb.sqlite_all("SELECT id, agent_id FROM peers")}
        room_row = next(r for r in sb.request("GET", "/api/rooms")[1]["rooms"] if r["id"] == ROOM)
        inside = {agents.get(i) for i in room_row["members"]}
        row["room"] = label_of(room_row["members"])
        row["bots"] = [{"alias": r["alias"], "agent": r["agent_id"]} for r in sb.sqlite_all("SELECT id, alias, agent_id FROM peers WHERE kind = 'openbot'") if r["id"] not in peers0 or r["id"] == sb.painter]
        renamed = any(b["agent"] == "painter" and b["alias"] == "게담" for b in row["bots"])
        # Named: 게담 is in and 그림 is not. Nobody: nothing stands in for it.
        row["pass"] = ("planner" in inside and "painter" not in inside) if name != "nobody" else (
            "painter" not in inside and not renamed and len(room_row["members"]) == 2)
    except Exception as exc:  # noqa: BLE001
        row["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        sb.stop()
    row["seconds"] = round(time.time() - started, 1)
    print(f"[{label}/{name}#{rep}] {row['seconds']}s {row['error'] or row['pass']}", flush=True)
    return row


def main() -> int:
    p = argparse.ArgumentParser()
    for flag in ("--before-repo", "--before", "--after-repo", "--after", "--out"):
        p.add_argument(flag, required=True)
    p.add_argument("--mode", choices=["mock", "live"], default="mock")
    p.add_argument("--prod-db")
    p.add_argument("--bun")
    p.add_argument("--reps", type=int, default=3)
    p.add_argument("--only", nargs="*", choices=list(SCENARIOS))
    p.add_argument("--builds", nargs="*", choices=["before", "after"], default=["before", "after"])
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--timeout", type=float, default=420)
    p.add_argument("--settle", type=float, default=90)
    args = p.parse_args()
    if args.mode == "live" and not args.prod_db:
        p.error("--prod-db is required for live mode")
    sys.path.insert(0, str(Path(args.after_repo) / "scripts"))
    import hubbot_rsi_suite as rsi

    rsi.HOST_INSTALLED_CLIS = []
    rsi.HOST_AGENTS = [*rsi.HOST_AGENTS, {"id": "painter", "name": "그림"}, {"id": "planner", "name": "게담"}, {"id": "collab", "name": "콜랩"}]
    jobs = [(label, name, rep) for rep in range(1, args.reps + 1)
            for name in (args.only or list(SCENARIOS)) for label in args.builds]
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        rows = []
        for row in pool.map(lambda j: run_one(rsi, args, *j), jobs):
            rows.append(row)
            Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
