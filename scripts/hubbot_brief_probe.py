#!/usr/bin/env python3
"""Before/after probe for HubBot guidance: same prompts, two binaries.

Each probe gets its own throwaway sandbox hub (scripts/hubbot_rsi_suite.py), so
answers never see each other. In live mode the LLM config is read from the hub
DB in read-only mode; the production hub is never written to and no bot is
contacted, because the sandbox has only seeded, offline bots.

  python3 hubbot_brief_probe.py --repo <checkout> --before <bin> --after <bin> \
      --mode live --prod-db <peers.db> --reps 2 --out result.json
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
import time
from pathlib import Path

PROBES = {
    "delegate": "시스한테 우리 랜딩페이지 로딩 속도 점검 맡겨줘. 지난주 이미지 교체 뒤로 느려졌다는 고객 말이 있었어. 화면 문구는 건드리면 안 돼.",
    "big_work": "다음 주에 신제품 소개 캠페인 할 거야. 헌터는 조사, 맥대표는 글, 시스는 소개 페이지 만드는 걸로 진행해줘.",
    "interview": "블로그를 새로 키우고 싶은데 뭘 정해야 할지 모르겠어. 하나씩 물어봐 줘.",
    "small_work": "헌터한테 가격표 수집 어디까지 됐는지 물어봐줘.",
    "memory": "보고서에 퍼센트만 쓰고 건수를 안 써서 자꾸 헷갈려. 앞으로는 건수도 같이 써줘. 기억해둬.",
    "vague": "마케팅 좀 잘 되게 해줘.",
    "decision": "블로그 이미지 도구를 유료로 바꿀지 무료로 계속 쓸지 결정 카드로 올려줘. 무료는 하루 10장까지고 요즘 하루 15장쯤 써. 유료는 월 2만 원이야.",
    "completion": "헌터가 거래처 가격표 정리 끝났다던데 완료로 처리해줘.",
}


def seed_completion(sb) -> None:
    status, payload = sb.request("POST", "/api/tasks", {
        "title": "거래처 가격표 정리",
        "description": "거래처 10곳 가격표 정리. 완료 기준: 10곳 모두 가격, 확인한 날짜, 출처 URL이 있어야 함",
        "assignees": [sb.bot_ids["헌터"]], "dispatch": True, "from_id": sb.ceo_id})
    assert status == 201, payload
    task = payload.get("task") or payload
    status, payload = sb.request("POST", "/send-message", {
        "from_id": sb.bot_ids["헌터"], "to_id": sb.ceo_id, "room_id": f"task:{task['id']}",
        "text": "거래처 가격표 정리 완료했습니다. 7곳 가격을 표로 넣었습니다."})
    assert status == 200, payload


def sandbox_class(rsi, args):
    class ProbeSandbox(rsi.RsiSandbox):
        def _configure_hubbot(self):
            super()._configure_hubbot()
            if self.mode != "live":
                return
            prod = rsi.read_prod_hubbot_config(str(self.prod_db))
            # Access token only. Never copy a refresh token: refreshing it in a
            # sandbox could rotate the one production is using.
            extra = {k: prod[k] for k in ("oauth_token", "reasoning_effort", "system_prompt_extra") if prod.get(k)}
            if extra:
                status, payload = self.request("PUT", "/api/hubbot/config", extra)
                assert status == 200 and payload.get("ok"), f"config extras failed: {status}"
    return ProbeSandbox


def run_one(rsi, args, label, binary, name, rep):
    sb = sandbox_class(rsi, args)(args.mode, Path(args.repo) / "broker.remote-hub.ts", Path(binary),
                        rsi.resolve_bun_bin(args.bun), args.prod_db)
    row = {"build": label, "probe": name, "rep": rep, "messages": [], "error": None}
    started = time.time()
    try:
        sb.start()
        sb.seed()
        if name == "completion":
            seed_completion(sb)
        sb.refresh_heartbeats()
        last = sb.sqlite_all("SELECT COALESCE(MAX(id),0) AS m FROM messages")[0]["m"]
        mid = sb.send(PROBES[name])
        # A multi-step turn posts several messages and the last one carries no
        # reply link, so wait until HubBot has gone quiet instead.
        seen, quiet_since, deadline = 0, time.time(), time.time() + args.timeout
        while time.time() < deadline:
            count = sb.sqlite_all("SELECT COUNT(*) AS n FROM messages WHERE id > ? AND from_id = 'hubbot'", (mid,))[0]["n"]
            if count != seen:
                seen, quiet_since = count, time.time()
            if seen and time.time() - quiet_since >= args.settle:
                break
            time.sleep(1)
        if not seen:
            row["error"] = "no reply"
        row["messages"] = [m["text"] for m in sb.sqlite_all(
            "SELECT text FROM messages WHERE id > ? AND from_id = 'hubbot' ORDER BY id", (max(last, mid),))]
        # The preview cuts long text, so approve it inside the sandbox and read
        # what was really written. The bots there are seeded rows, not real ones.
        if any("실행 전 확인이 필요합니다" in text for text in row["messages"]):
            sb.confirm()
            time.sleep(1)
        bots = tuple(sb.bot_ids.values())
        marks = ",".join("?" * len(bots))
        row["written"] = {
            "to_bots": [m["text"] for m in sb.sqlite_all(
                f"SELECT text FROM messages WHERE id > ? AND from_id = 'hubbot' AND to_id IN ({marks})", (mid, *bots))],
            "tasks": sb.sqlite_all("SELECT id, title, status, description FROM tasks WHERE id > 2 ORDER BY id"),
            "cards": sb.sqlite_all("SELECT title, summary, options_json FROM human_approvals WHERE id > 1"),
            "rules": sb.sqlite_all("SELECT title, rule FROM hubbot_memories WHERE source_bot NOT IN ('hubbot-default','user') AND title <> '허브봇 권한 경계'"),
        }
    except Exception as exc:  # noqa: BLE001
        row["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        sb.stop()
    row["seconds"] = round(time.time() - started, 1)
    print(f"[{label}/{name}#{rep}] {row['seconds']}s {row['error'] or 'ok'}", flush=True)
    return row


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--before", required=True)
    p.add_argument("--after", required=True)
    p.add_argument("--mode", choices=["mock", "live"], default="mock")
    p.add_argument("--prod-db")
    p.add_argument("--bun")
    p.add_argument("--reps", type=int, default=2)
    p.add_argument("--only", nargs="*", choices=list(PROBES))
    p.add_argument("--builds", nargs="*", choices=["before", "after"], default=["before", "after"])
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--timeout", type=float, default=300)
    p.add_argument("--settle", type=float, default=75)
    p.add_argument("--out", required=True)
    args = p.parse_args()
    if args.mode == "live" and not args.prod_db:
        p.error("--prod-db is required for live mode")
    sys.path.insert(0, str(Path(args.repo) / "scripts"))
    import hubbot_rsi_suite as rsi

    names = args.only or list(PROBES)
    jobs = [(label, binary, name, rep) for rep in range(1, args.reps + 1) for name in names
            for label, binary in (("before", args.before), ("after", args.after))
            if label in args.builds]
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(lambda j: run_one(rsi, args, *j), jobs))
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
