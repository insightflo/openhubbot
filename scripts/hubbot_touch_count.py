#!/usr/bin/env python3
"""Read-only: how often did the person have to touch something, and what for.

Usage: hubbot_touch_count.py <hub.db> [--days 5]
Opens the database read-only and prints one JSON document. Nothing is written.
"""
import argparse
import datetime as dt
import json
import re
import sqlite3

SECRET = re.compile(r"(sk-|hf_|ghp_|xox|AIza|eyJ)[A-Za-z0-9_\-\.]{8,}|[A-Za-z0-9_\-]{40,}")
CARD = "실행 전 확인이 필요합니다"
CONFIRM = re.compile(r"^\s*(✅|확인|응|네|예|ㅇㅇ|ok|오케이|진행|바로 실행|승인|그래|좋아)", re.I)
CANCEL = re.compile(r"^\s*(❌|취소|아니)")
OFFER = re.compile(r"(진행할까요|할까요\?|드릴까요|확인해 주시면|승인해 주시면|말씀해 주시면|알려 주시면|결정해 주시면|눌러 주)")


def clip(text, n=170):
    return SECRET.sub("[masked]", re.sub(r"\s+", " ", text or "")).strip()[:n]


def ts(value):
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--days", type=int, default=5)
    a = ap.parse_args()
    db = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=a.days)).strftime("%Y-%m-%dT%H:%M:%S")
    people = {r["id"] for r in db.execute("SELECT id FROM peers WHERE role = 'human'")}
    marks = ",".join("?" * len(people))
    out = {"since": since}

    rows = db.execute(
        f"""SELECT id, from_id, to_id, room_id, text, sent_at FROM messages
            WHERE sent_at >= ? AND ((from_id = 'hubbot' AND to_id IN ({marks})) OR (from_id IN ({marks}) AND (to_id = 'hubbot' OR room_id = 'direct:hubbot')))
            ORDER BY id""",
        (since, *people, *people),
    ).fetchall()
    cards, said, offers = [], [], 0
    for i, r in enumerate(rows):
        if r["from_id"] == "hubbot":
            if CARD in r["text"]:
                body = r["text"].split(CARD, 1)[1]
                card = {"id": r["id"], "at": r["sent_at"], "what": clip(body.split("[선택지]")[0], 330), "end": "no answer", "sec": None}
                for n in rows[i + 1:]:
                    gap = (ts(n["sent_at"]) - ts(r["sent_at"])).total_seconds()
                    if n["from_id"] == "hubbot" and CARD in n["text"]:
                        card["end"] = "replaced by a newer card" if gap < 600 else "expired"
                        card["sec"] = int(gap)
                        break
                    if n["from_id"] in people:
                        card["sec"] = int(gap)
                        kind = "pressed" if CONFIRM.search(n["text"]) else "cancelled" if CANCEL.search(n["text"]) else "other words"
                        card["end"] = kind if gap < 600 else f"expired ({kind} later)"
                        card["answer"] = clip(n["text"], 80)
                        break
                cards.append(card)
            elif OFFER.search(r["text"][-260:]):
                offers += 1
        else:
            said.append({"id": r["id"], "at": r["sent_at"], "text": clip(r["text"])})
    out["cards"], out["said_to_hubbot"], out["hubbot_ended_on_an_ask"] = cards, said, offers

    out["approvals"] = [
        {
            "id": r["id"], "by": r["requester_alias"], "title": clip(r["title"], 100), "what": clip(r["summary"], 200),
            "status": r["status"], "picked": clip(r["selected_option"] or "", 80), "note": clip(r["decision_note"] or "", 80),
            "person_decided": r["decided_by"] in people, "at": r["created_at"], "decided_at": r["decided_at"],
        }
        for r in db.execute("SELECT * FROM human_approvals WHERE created_at >= ? OR decided_at >= ? ORDER BY id", (since, since))
    ]
    out["activity_by_person"] = [
        dict(r)
        for r in db.execute(
            f"SELECT kind, substr(summary, 1, 60) AS summary, count(*) AS n FROM activity_events WHERE created_at >= ? AND actor_id IN ({marks}) GROUP BY 1, 2 ORDER BY n DESC LIMIT 80",
            (since, *people),
        )
    ]
    closed = []
    for r in db.execute("SELECT id, title, status, created_by, updates_json, completed_at, updated_at FROM tasks WHERE updated_at >= ?", (since,)):
        ups = [u for u in json.loads(r["updates_json"] or "[]") if isinstance(u, dict)]
        closed.append({
            "id": r["id"], "title": clip(r["title"], 70), "status": r["status"], "made_by_person": r["created_by"] in people or r["created_by"] == "dashboard",
            "completed_at": r["completed_at"], "updated_at": r["updated_at"],
            "last": [{"by": "person" if u.get("by") in people else u.get("by"), "kind": u.get("kind"), "at": u.get("at"), "text": clip(str(u.get("text") or ""), 70)} for u in ups[-3:]],
        })
    out["tasks"] = closed
    if db.execute("SELECT 1 FROM sqlite_master WHERE name = 'hub_settings'").fetchone():
        cols = [c[1] for c in db.execute("PRAGMA table_info(hub_settings)")]
        out["hub_settings_columns"] = cols
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
