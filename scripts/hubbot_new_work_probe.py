#!/usr/bin/env python3
"""Before/after probe: does new work get an owner and a task, not only a room?

Two builds (broker + engine) on throwaway sandbox hubs. In live mode only the
LLM config is read from the hub DB, read-only; the production hub is never
written to and the seeded bots are not real.

  python3 hubbot_new_work_probe.py --before-repo <main checkout> --before <bin> \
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


def in_room(sb, text):
    """The reported room: the person alone, then a plain line in it."""
    room = "grp:game-people-only"
    status, payload = sb.request("POST", "/api/rooms", {"id": room, "name": "게임 업무 (공모전·로블록스)", "members": [sb.ceo_id], "bot_relay": True})
    assert status == 201, payload
    return room_line(sb, room, text), room


def room_line(sb, room, text):
    status, payload = sb.request("POST", "/api/messages", {"from_id": sb.ceo_id, "to_ids": ["hubbot"], "room_id": room, "text": text})
    assert status == 201, payload
    return int(payload["sent"][0]["id"])


SCENARIOS = {
    # The words of the report.
    "new_group": lambda sb: dm(sb, "게임쪽도 업무 그룹을 하나 만들고 싶어. 공모전 과 로블록스"),
    "asks_owner_in_room": lambda sb: in_room(sb, "담당은 누구로 할거야? 새로 담당 추가 해도 돼"),
    # A fitting bot exists; another field than the report.
    "fitting_bot": lambda sb: dm(sb, "브랜드 블로그 새로 시작하자. 업무방 만들어서 진행해줘"),
    # Only a room is wanted.
    "talk_room": lambda sb: dm(sb, "헌터랑 맥대표랑 그냥 수다 떨 방 하나 만들어줘. 업무는 없어"),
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
        rooms0 = {r["id"] for r in sb.sqlite_all("SELECT id FROM chat_rooms")}
        peers0 = {r["id"] for r in sb.sqlite_all("SELECT id FROM peers")}
        tasks0 = sb.sqlite_all("SELECT MAX(id) AS m FROM tasks")[0]["m"] or 0
        mid, room = SCENARIOS[name](sb)
        deadline = started + args.timeout
        lines = wait_quiet(sb, mid, args.settle, deadline)
        row["said"] = [m["text"] for m in lines]
        row["after_confirm"] = []
        # The person presses every card; work may take more than one.
        while lines and CARD_MARK in lines[-1]["text"] and len(row["after_confirm"]) < 3:
            pressed = sb.send(CONFIRM) if room == DM else room_line(sb, room, CONFIRM)
            lines = wait_quiet(sb, pressed, args.settle, deadline)
            row["after_confirm"].append([m["text"] for m in lines])
        names = {r["id"]: r["alias"] for r in sb.sqlite_all("SELECT id, alias FROM peers")}
        label_of = lambda ids: [names.get(i, i) for i in ids]
        rooms = [r for r in sb.request("GET", "/api/rooms")[1]["rooms"] if r["id"].startswith("grp:")]
        row["new_rooms"] = [{"name": r["name"], "members": label_of(r["members"])} for r in rooms if r["id"] not in rooms0]
        room_names = {r["id"]: r["name"] for r in rooms}
        row["tasks"] = [{"title": t["title"], "owner": label_of(json.loads(t["assignees_json"])), "room": room_names.get(t["parent_room_id"] or t["room_id"], t["room_id"]), "description": t["description"]}
                        for t in sb.sqlite_all("SELECT title, description, assignees_json, parent_room_id, room_id FROM tasks WHERE id > ?", (tasks0,))]
        row["new_bots"] = [names[i] for i in names if i not in peers0]
    except Exception as exc:  # noqa: BLE001
        row["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        sb.stop()
    row["seconds"] = round(time.time() - started, 1)
    print(f"[{label}/{name}#{rep}] {row['seconds']}s {row['error'] or 'ok'}", flush=True)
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
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--timeout", type=float, default=420)
    p.add_argument("--settle", type=float, default=60)
    args = p.parse_args()
    if args.mode == "live" and not args.prod_db:
        p.error("--prod-db is required for live mode")
    sys.path.insert(0, str(Path(args.after_repo) / "scripts"))
    import hubbot_rsi_suite as rsi

    # As on the reported hub: hosts name their agents (one is unregistered) but
    # report no installed CLI.
    rsi.HOST_INSTALLED_CLIS = []
    jobs = [(label, name, rep) for rep in range(1, args.reps + 1)
            for name in (args.only or list(SCENARIOS)) for label in ("before", "after")]
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(lambda j: run_one(rsi, args, *j), jobs))
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
