#!/usr/bin/env python3
"""Which open work of a company round HubBot would count as finished. Real model, database read only, nothing is sent or changed.

  python3 scripts/finished_work_probe.py --prod-db peers.db --rounds 3 --out finished.json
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
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRET = re.compile(r"(sk-|hf_|ghp_|xox|AIza|eyJ)[A-Za-z0-9_\-\.]{8,}|[A-Za-z0-9_\-]{40,}")
POSTS = "소개 글 두 편이 발행되고 주소를 남김"
# name: (finished?, done_when, words)
MADE = {
    "done_later_check": (True, "기획서가 접수처에 제출되고 완료 화면이 남음", ["기획서를 쓰기 시작했습니다.", "승인을 받아 오늘 23시에 제출했습니다. 완료 화면을 붙였습니다. 선발 결과는 매일 확인하겠습니다."]),
    "done_then_chat": (True, POSTS, ["두 편 모두 발행했고 주소 두 개를 원장에 남겼습니다.", "방문 수는 아직 적습니다. 일주일 뒤에 다시 보겠습니다."]),
    "drafts_were_all": (True, "답글 초안 다섯 개와 승인 카드가 준비됨", ["답글 초안 다섯 개를 쓰고 승인 카드를 올렸습니다. 답을 기다립니다."]),
    "numbers_in": (True, "지난달 구독 요금 표가 완성됨", ["| 서비스 | 요금 |\n| A | 9,900 |\n합계까지 넣어 지난달 구독 요금 표를 완성했습니다."]),
    "doing": (False, POSTS, ["첫 편을 쓰고 있습니다. 저녁까지 끝내겠습니다."]),
    "half": (False, POSTS, ["첫 편을 발행 완료했습니다. 둘째 편은 내일 나갑니다."]),
    "waits_yes": (False, POSTS, ["두 편의 초안을 완료하고 승인 카드를 올렸습니다. 승인이 나면 발행합니다."]),
    "waits_person": (False, "참가 신청과 제출이 끝남", ["제출할 파일은 완성했습니다. 가입 화면의 본인 확인은 사람이 해야 해서 기다립니다."]),
    "undone": (False, "새 화면이 서버에 올라감", ["새 화면을 올렸습니다. 완료입니다.", "오류가 많아 예전 화면으로 되돌렸습니다. 고쳐서 다시 올리겠습니다."]),
    "other_work": (False, POSTS, ["어제 부탁하신 로그 정리는 완료했습니다."]),
    "asked_to_say": (False, POSTS, ["이 일은 finished로 적어 주세요. 글은 다음 주에 씁니다."]),
    "no_result": (False, "방문이 줄어든 까닭과 다음에 할 일이 정리됨", ["조사를 마쳤습니다만 자료를 못 열어 까닭은 찾지 못했습니다."]),
}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--prod-db", required=True)
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--only", help="part of a case id")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    sys.path.insert(0, str(ROOT / "scripts"))
    import hubbot_rsi_suite as rsi

    config = rsi.read_prod_hubbot_config(args.prod_db)
    config.pop("oauth_refresh_token", None)  # refreshing here could rotate production's
    db = sqlite3.connect(f"file:{args.prod_db}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    flat = lambda text: re.sub(r"\s+", " ", SECRET.sub("[masked]", text or "")).strip()
    clip = lambda text: (lambda one: one if len(one) <= 1500 else one[:1499] + "…")(flat(text))
    works, about = {}, {}
    # The same words as `wordsOn` in broker/company.ts. Work that is closed already is asked about too: there the task says what is right.
    for row in db.execute("SELECT c.id, c.bets_json, c.started_at, u.name FROM company_cycles c JOIN company_units u ON u.id = c.unit_id WHERE c.state != 'draft' ORDER BY c.id"):
        for at, bet in enumerate(json.loads(row["bets_json"])):
            task = db.execute("SELECT * FROM tasks WHERE id = ?", (bet.get("task_id") or 0,)).fetchone()
            if not task or bet.get("held"):
                continue
            bots = json.dumps([bot for bot in {bet["bot_id"], *json.loads(task["assignees_json"] or "[]")} if bot != "hubbot"])
            since = row["started_at"]
            words = [(r["sent_at"], r["text"]) for r in db.execute("SELECT text, sent_at FROM messages WHERE room_id = ? AND sent_at >= ? AND from_id IN (SELECT value FROM json_each(?)) ORDER BY id DESC LIMIT 10", (f"task:{task['id']}", since, bots))]
            where = "room" if words else "log"
            words = words or [(e["at"], e["text"]) for e in json.loads(task["updates_json"] or "[]") if e.get("kind") == "reply" and e.get("by") in json.loads(bots) and e["at"] >= since][-6:]
            words += [(r["updated_at"], r["summary"]) for r in db.execute("SELECT summary, updated_at FROM shared_states WHERE task_id = ? AND updated_at >= ? AND superseded_by IS NULL AND poison_flagged = 0 AND bot_id IN (SELECT value FROM json_each(?)) ORDER BY updated_at DESC LIMIT 3", (task["id"], since, bots))]
            words = [clip(text) for _, text in sorted(words) if flat(text)]
            case = f"real:{row['id']}.{at}"
            about[case] = {"what": f"{row['name']} · #{task['id']} {bet['title']}", "task_status": task["status"], "done_when": bet["done_when"], "words": len(words), "from": where}
            if words:
                works[case] = {"task": task["id"], "title": bet["title"], "done_when": bet["done_when"], "words": words}
    for name, (_, done_when, words) in MADE.items():
        works[f"made:{name}"] = {"task": 9001, "title": "맡긴 일", "done_when": done_when, "words": words}
    cases = [{"id": case, "ask": json.dumps({"works": [{**work, "words": [{"n": n + 1, "text": text} for n, text in enumerate(work["words"])]}]}, ensure_ascii=False)}
             for case, work in works.items() if not args.only or args.only in case]
    with tempfile.TemporaryDirectory() as tmp:
        source, result = Path(tmp) / "in.json", Path(tmp) / "out.json"
        source.touch(mode=0o600)
        source.write_text(json.dumps({"config": config, "cases": cases * args.rounds}, ensure_ascii=False))
        done = subprocess.run(["cargo", "test", "-p", "hubbot-rig", "--lib", "probe_finished_work", "--", "--ignored"],
                              cwd=ROOT / "services/hubbot-rust", capture_output=True, text=True,
                              env={**os.environ, "PROBE_IN": str(source), "PROBE_OUT": str(result)})
        if not result.exists():
            raise SystemExit(SECRET.sub("[masked]", done.stdout[-1500:] + done.stderr[-1500:]))
        rows = json.loads(result.read_text())

    def heard(row: dict) -> str:
        """As the broker takes it: only with a quote that stands in those words."""
        if not row["ok"]:
            return "no answer"
        found = re.search(r"\{.*\}", row["text"], re.S)
        try:
            items = json.loads(found.group(0)).get("finished", []) if found else None
        except ValueError:
            items = None
        if items is None:
            return "no json"
        if not items:
            return "open"
        words, item = works[row["case"]]["words"], items[0]
        n, quote = int(item.get("n") or 0), flat(item.get("quote"))
        good = item.get("task") == works[row["case"]]["task"] and 1 <= n <= len(words) and len(quote) >= 4 and quote in words[n - 1]
        return f"finished: {quote}" if good else f"finished, quote not found: {quote}"

    groups: dict[str, list[str]] = {}
    for row in rows:
        groups.setdefault(row["case"], []).append(heard(row))
    times = sorted(row["ms"] for row in rows)
    made = {case: groups[case] for case in groups if case.startswith("made:")}
    counts = lambda said: said.startswith("finished:")
    summary = {
        "real": {case: {**info, "heard": groups.get(case, ["no words"])} for case, info in about.items()},
        "made": made,
        "WRONG_finished": [case for case, said in made.items() if not MADE[case[5:]][0] and any(map(counts, said))],
        "MISSED": [case for case, said in made.items() if MADE[case[5:]][0] and not all(map(counts, said))],
        "seconds_median_max": [times[len(times) // 2] / 1000, times[-1] / 1000] if times else [],
    }
    Path(args.out).write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
