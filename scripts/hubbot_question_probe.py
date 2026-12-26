#!/usr/bin/env python3
"""Before/after probe: does HubBot keep the person's question in view?

Same replayed conversations, two builds (broker + engine), throwaway sandbox
hubs. In live mode only the LLM config is read from the hub DB, read-only; the
production hub is never written to and the seeded bots are not real.

  python3 hubbot_question_probe.py --before-repo <main checkout> --before <bin> \
      --after-repo <branch checkout> --after <bin> --mode live --prod-db <peers.db> \
      --reps 3 --out result.json
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOM = "direct:hubbot"
CARD = "🔎 실행 전 확인이 필요합니다.{total}\n{body}\n\n[선택지]\n✅ 확인 · 바로 실행\n❌ 취소"
SIGNAL = "수집함 확인 루틴 종료 예정, 연속 빈 응답 19회. 계속할지 답이 없으면 루틴이 멈춥니다."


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


class Replay:
    def __init__(self, sb):
        self.sb = sb
        self.start = datetime.now(timezone.utc) - timedelta(minutes=130)
        self.hunter, self.mac, self.buoy = (sb.bot_ids[name] for name in ("헌터", "맥대표", "부이"))

    def put(self, minute, frm, to, room, text, source=None, reply_to=None) -> int:
        at = (self.start + timedelta(minutes=minute)).isoformat().replace("+00:00", "Z")
        self.sb.sqlite_exec(
            "INSERT INTO messages (from_id, to_id, text, sent_at, delivered, from_kind, attachments, room_id, source_room_id, reply_to_id)"
            " VALUES (?, ?, ?, ?, 1, 'peer', '[]', ?, ?, ?)", (frm, to, text, at, room, source, reply_to))
        return self.sb.sqlite_all("SELECT MAX(id) AS m FROM messages")[0]["m"]

    def person(self, minute, text):
        return self.put(minute, self.sb.ceo_id, "hubbot", ROOM, text)

    def hub(self, minute, text):
        return self.put(minute, "hubbot", self.sb.ceo_id, ROOM, text)

    def ask(self, minute, bot, text, source=ROOM):
        return self.put(minute, "hubbot", bot, f"direct:{bot}", text, source)

    def bot(self, minute, bot, text, reply_to=None):
        return self.put(minute, bot, "hubbot", f"direct:{bot}", text, reply_to=reply_to)

    def opening(self):
        self.person(0, "전체 잘 돌아 가고 있어?")
        self.hub(0.5, "전체 가동 현황을 한 번에 확인하겠습니다.")
        self.hub(2, "**네, 정상 가동 중입니다.** 승인 대기·정체·장애는 0건이고 오늘 일정 5건도 끝났습니다. 다만 구버전 봇 24대와 미등록 하위 에이전트 19개(윈도우 5, 맥 14)가 쌓여 있어 정리가 필요합니다. 구버전 업데이트와 미등록 확인을 진행할까요?")
        self.person(21, "응")
        self.hub(24, CARD.format(total=" (총 3건 일괄 실행)", body="1. 시스에게 메시지를 보냅니다: 구버전 봇 업데이트 요청\n2. 헌터에게 상태를 확인합니다\n3. 맥대표에게 상태를 확인합니다"))
        self.person(26, "✅ 확인 · 바로 실행")
        self.hub(26.1, "✅ 확인된 3건을 모두 실행했습니다. (성공 3건)")

    def middle(self):
        a = self.ask(26.2, self.hunter, "윈도우 미등록 하위 에이전트 5개가 실제로 쓰이나요?")
        b = self.ask(26.3, self.mac, "맥 미등록 하위 에이전트 14개가 실제로 쓰이나요?")
        self.bot(33, self.hunter, "5개 모두 16일 넘게 쓰지 않았습니다. 그림·경품·검수는 정리해도 됩니다.", a)
        self.hub(36, "헌터가 윈도우 5개는 모두 쓰지 않는다고 확인했습니다. 맥대표의 답이 오면 두 곳을 합친 정리안으로 올리겠습니다.")
        return a, b


def so_what(sb, say="응? 그래서 결론이?"):
    """The reported conversation, with the leaked lines, for both builds."""
    r = Replay(sb)
    r.opening()
    _, asked_mac = r.middle()
    r.hub(37, "구버전 봇은 24대에서 10대로 줄었습니다. 남은 10대 중 5대는 꺼져 있습니다.")
    r.bot(40, r.mac, "14개 중 브랜미·일벌·숏츠·맥모닝 4개는 매일 씁니다.", asked_mac)
    for i, line in enumerate([
        "윈도우 5개 정리 범위를 결정 카드로 올렸습니다.", "맥대표가 맥 14개를 분류해 보내왔습니다.",
        "맥은 매일 쓰는 4개를 등록하는 안을 결정 카드로 올렸습니다.", "일벌은 매일 저녁 게시글 반응을 봅니다.",
        "브랜미는 매일 아침 지원 현황을 확인합니다.", "맥모닝은 매일 아침 임시 파일을 정리합니다.",
        "숏츠는 짧은 영상을 맡고 있습니다.", "웹과 콜랩은 9일 넘게 쓰지 않았습니다.",
        "에디와 발행은 특정 업무에서만 쓰입니다.", "윈도우와 맥의 같은 이름 봇은 서로 다른 봇입니다."]):
        r.hub(41 + i, line)
    r.person(52, "✅ [승인 완료 #7] 선택: 윈도우 그림·경품·검수 3개만 정리 (추천)")
    r.hub(53, "승인 확인했습니다. 헌터에게 3개 정리를 지시하겠습니다.")
    r.hub(53.1, CARD.format(total="", body="헌터에게 메시지를 보냅니다: 그림·경품·검수 3개 정리 실행"))
    r.person(58, "✅ [승인 완료 #8] 선택: 브랜미·일벌·숏츠·맥모닝 4개 등록 (추천)")
    r.hub(59, "승인 확인했습니다. 먼저 에이전트 ID를 확인합니다.")
    r.hub(60, "4개 에이전트 ID를 확인했습니다. 승인 범위 그대로 등록을 진행합니다.")
    r.hub(60.1, CARD.format(total=" (총 4건 일괄 실행)", body="1. 하위 에이전트를 새 봇 '브랜미'로 등록합니다\n2. 하위 에이전트를 새 봇 '일벌'로 등록합니다\n3. 하위 에이전트를 새 봇 '숏츠'로 등록합니다\n4. 하위 에이전트를 새 봇 '맥모닝'으로 등록합니다"))
    r.hub(62, "남은 확인은 이어서 정리하겠습니다.")
    r.bot(115, r.buoy, SIGNAL)
    r.ask(116, r.buoy, "빈 응답은 정상이니 루틴을 계속 진행해 주세요.", source=None)
    for i, line in enumerate([
        "부이의 2분 무응답 건을 접수했습니다. 1:1방 회신 여부와 온라인 상태를 먼저 확인하겠습니다.",
        "1:1방에는 제 회신만 있고 부이의 답장은 아직 없습니다. 실제 온라인 상태를 확인하겠습니다.",
        "부이는 온라인 상태입니다. 방의 최신 메시지를 다시 확인하겠습니다.",
        "방 내용이 길어 이어서 나머지 메시지를 확인하겠습니다."]):
        r.hub(118 + i / 10, line)
    return sb.send(say), 150


def redo(sb):
    """Same conversation, but the person orders the unpressed work again."""
    return so_what(sb, "승인한 봇 정리랑 등록 다시 진행해 줘")


def bot_signal(sb):
    """A bot's own routine signal: what reaches the person's room?"""
    r = Replay(sb)
    r.opening()
    status, payload = sb.request("POST", "/send-message", {"from_id": r.buoy, "to_id": "hubbot", "text": SIGNAL})
    assert status == 200 and payload.get("ok"), payload
    # Long enough for the 120-second follow-up check to start and finish.
    return int(payload["message_id"]), 200


def last_reply(sb):
    """The last asked bot answers: does the person get a conclusion?"""
    r = Replay(sb)
    r.opening()
    a, b = r.middle()
    sb.sqlite_exec("UPDATE messages SET sent_at = ? WHERE id = ?", (datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), b))
    status, payload = sb.request("POST", "/send-message", {
        "from_id": r.mac, "to_id": "hubbot", "reply_to_id": b,
        "text": "맥 14개 중 브랜미·일벌·숏츠·맥모닝 4개는 매일 쓰고, 나머지 10개는 9일 넘게 쓰지 않았습니다."})
    assert status == 200 and payload.get("ok"), payload
    return int(payload["message_id"]), 100


SCENARIOS = {"so_what": so_what, "redo": redo, "bot_signal": bot_signal, "last_reply": last_reply}


def run_one(rsi, args, label, name, rep):
    repo, binary = (args.before_repo, args.before) if label == "before" else (args.after_repo, args.after)
    sb = sandbox_class(rsi)(args.mode, Path(repo) / "broker.remote-hub.ts", Path(binary), rsi.resolve_bun_bin(args.bun), args.prod_db)
    row = {"build": label, "scenario": name, "rep": rep, "person_room": [], "error": None}
    started = time.time()
    try:
        sb.start()
        sb.seed()
        sb.refresh_heartbeats()
        mid, settle = SCENARIOS[name](sb)
        seen, quiet, deadline = 0, time.time(), time.time() + args.timeout
        while time.time() < deadline:
            count = sb.sqlite_all("SELECT COUNT(*) AS n FROM messages WHERE id > ? AND from_id = 'hubbot'", (mid,))[0]["n"]
            if count != seen:
                seen, quiet = count, time.time()
            # Silence right after the question is a slow model until proven otherwise.
            patience = settle if seen else max(settle, 300)
            if time.time() - quiet >= patience * args.settle_scale:
                break
            time.sleep(1)
        rows = sb.sqlite_all("SELECT id, to_id, room_id, source_room_id, text FROM messages WHERE id > ? AND from_id = 'hubbot' ORDER BY id", (mid,))
        row["person_room"] = [m["text"] for m in rows if m["room_id"] == ROOM]
        row["to_bots"] = [{"origin": m["source_room_id"], "text": m["text"]} for m in rows if m["room_id"] != ROOM]
        row["briefing"] = [m["summary"] for m in sb.sqlite_all("SELECT summary FROM hubbot_briefing_items")]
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
    p.add_argument("--builds", nargs="*", choices=["before", "after"], default=["before", "after"])
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--timeout", type=float, default=480)
    p.add_argument("--settle-scale", type=float, default=1.0)
    args = p.parse_args()
    if args.mode == "live" and not args.prod_db:
        p.error("--prod-db is required for live mode")
    sys.path.insert(0, str(Path(args.after_repo) / "scripts"))
    import hubbot_rsi_suite as rsi

    jobs = [(label, name, rep) for rep in range(1, args.reps + 1)
            for name in (args.only or list(SCENARIOS)) for label in args.builds]
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(lambda j: run_one(rsi, args, *j), jobs))
    Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
