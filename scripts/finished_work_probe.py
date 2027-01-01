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
from datetime import datetime, timedelta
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
    "sent_back": (False, POSTS, ["두 편 모두 발행했고 주소를 남겼습니다.", ("대표님", "두 편 다 사실이 틀렸어요. 내리고 다시 써 주세요."), "알겠습니다. 내리고 다시 쓰겠습니다."]),
    "handed_over": (False, POSTS, ["두 편 모두 발행했고 주소를 남겼습니다.", ("허브봇", "확인해 보니 글이 올라가 있지 않아 다른 봇에게 넘깁니다."), "넘겨받았습니다. 오늘 첫 편부터 쓰겠습니다."]),
    "done_after_handover": (True, POSTS, ["첫 편에서 막혔습니다.", ("허브봇", "다른 봇에게 넘깁니다."), "두 편 모두 발행했고 주소 두 개를 남겼습니다."]),
    "blocked_row": (False, POSTS, ["[원장 blocked] 소개 글 두 편 발행 준비 완료 / 다음: 로그인이 풀려 있어 사람이 다시 로그인"]),
    "only_helper_says": (False, POSTS, ["첫 편을 쓰는 중입니다.", ("검수봇", "두 편 모두 발행됐고 주소도 남아 있습니다.")]),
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
    flat = lambda text: re.sub(r"\s+", " ", SECRET.sub("[masked]", str(text or ""))).strip()
    ends = lambda text: (lambda one: one if len(one) <= 1500 else f"{one[:900]} … {one[-580:]}")(flat(text))
    stamp = lambda at, minutes: (datetime.fromisoformat(at.replace("Z", "+00:00")) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.") + at[20:23] + "Z"
    names = {row["id"]: row["name"] for row in db.execute("SELECT id, COALESCE(NULLIF(alias, ''), id) AS name FROM peers")}
    works, about = {}, {}
    # The same words as `wordsOn` in broker/company.ts. Work that is closed already is asked about too: there the task says what is right.
    for row in db.execute("SELECT c.id, c.bets_json, c.started_at, u.name FROM company_cycles c JOIN company_units u ON u.id = c.unit_id WHERE c.state != 'draft' ORDER BY c.id"):
        for at, bet in enumerate(json.loads(row["bets_json"])):
            task = db.execute("SELECT * FROM tasks WHERE id = ?", (bet.get("task_id") or 0,)).fetchone()
            if not task or bet.get("held"):
                continue
            since = row["started_at"]
            log = [entry for entry in json.loads(task["updates_json"] or "[]") if entry["at"] >= since]
            bots = {bet["bot_id"], *json.loads(task["assignees_json"] or "[]"), *(entry["by"] for entry in log if entry.get("kind") == "reply")} - {"hubbot"}
            sent = {m["id"]: m for m in db.execute("SELECT id, from_id, text, sent_at FROM messages WHERE room_id = ? AND sent_at >= ? AND COALESCE(from_kind, '') != 'system' ORDER BY id DESC LIMIT 12", (f"task:{task['id']}", since))}
            lines = []
            for entry in log[-12:]:
                start = re.sub("…$", "", flat(entry["text"]))[:60]
                whole = next((m for m in db.execute("SELECT id, from_id, text, sent_at FROM messages WHERE from_id = ? AND sent_at BETWEEN ? AND ? ORDER BY id DESC LIMIT 5", (entry["by"], stamp(entry["at"], -1), stamp(entry["at"], 1)))
                              if flat(m["text"]).startswith(start)), None) if entry.get("kind") == "reply" and start else None
                if whole:
                    sent[whole["id"]] = whole
                else:
                    lines.append((entry["at"], entry["by"], entry.get("kind") == "reply" and entry["by"] in bots, entry["text"]))
            lines += [(m["sent_at"], m["from_id"], m["from_id"] in bots, m["text"]) for m in sent.values()]
            for s_ in db.execute("SELECT * FROM shared_states WHERE task_id = ? AND updated_at >= ? AND superseded_by IS NULL AND poison_flagged = 0 ORDER BY updated_at DESC LIMIT 4", (task["id"], since)):
                lines.append((s_["updated_at"], s_["bot_id"], s_["bot_id"] in bots, f"[원장 {s_['status']}{', 사람의 결정을 기다림' if s_['needs_ceo_decision'] else ''}] {ends(s_['summary'])}{' / 다음: ' + s_['next_action'] if flat(s_['next_action']) else ''}"))
            words = [{"by": "허브봇" if by == "hubbot" else names.get(by, by), "worker": own, "text": ends(text)} for _, by, own, text in sorted(lines, key=lambda line: line[0]) if flat(text)][-16:]
            case = f"real:{row['id']}.{at}"
            about[case] = {"what": f"{row['name']} · #{task['id']} {bet['title']}", "task_status": task["status"], "done_when": bet["done_when"], "words": len(words), "own": sum(word["worker"] for word in words)}
            if any(word["worker"] for word in words):
                works[case] = {"task": task["id"], "title": bet["title"], "done_when": bet["done_when"], "words": words}
    for name, (_, done_when, words) in MADE.items():
        works[f"made:{name}"] = {"task": 9001, "title": "맡긴 일", "done_when": done_when, "words": [{"by": word[0], "worker": False, "text": word[1]} if isinstance(word, tuple) else {"by": "담당 봇", "worker": True, "text": word} for word in words]}
    cases = [{"id": case, "ask": json.dumps({"works": [{**work, "words": [{"n": n + 1, **word} for n, word in enumerate(work["words"])]}]}, ensure_ascii=False)}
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
        good = item.get("task") == works[row["case"]]["task"] and 1 <= n <= len(words) and words[n - 1]["worker"] and len(quote) >= 4 and quote in flat(words[n - 1]["text"])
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
