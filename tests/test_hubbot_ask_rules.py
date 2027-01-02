"""What HubBot no longer asks about: who may store such a rule and stop it.

A real broker, no model. HubBot's side (when a rule applies, when it proposes
one) is tested in services/hubbot-rust `engine_rules_tests.rs`.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from typing import Any

from tests.test_hubbot_ops import (
    HUBBOT_BIN,
    REPO_ROOT,
    HubBotOpsTestCase,
    MockLLMServer,
    _openai_text,
    _openai_tool_call,
    _wait_for,
)

WORDS = "시험에서 찾은 문제의 수정 요청을 알파에게 보내기"
RUST = REPO_ROOT / "services/hubbot-rust/crates/hubbot-rig/src/ask_rules.rs"


class HubBotAskRulesTests(HubBotOpsTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.owner = self.create_peer("대표", "human")
        self.alpha = self.create_peer("알파")
        self.beta = self.create_peer("베타")

    def message(self, from_id: str, to_id: str, text: str, minutes: float = 0) -> int:
        at = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        with closing(sqlite3.connect(self.db_path)) as db, db:
            cur = db.execute(
                "INSERT INTO messages (from_id, to_id, text, sent_at, room_id) VALUES (?, ?, ?, ?, 'direct:hubbot')",
                (from_id, to_id, text, at),
            )
            return int(cur.lastrowid or 0)

    def card(self, words: str, minutes: float = 1, kind: str = "봇에게 메시지 보내기", bots: str = "알파") -> int:
        """HubBot's card, and the owner's press on it."""
        self.message("hubbot", self.owner, "🔎 실행 전 확인이 필요합니다. (총 2건 일괄 실행)\n"
                     f"1. 앞으로 묻지 않기: {words}\n일의 종류: {kind}\n대상 봇: {bots}\n2. 다른 일\n\n[선택지]\n✅ 확인", minutes)
        return self.message(self.owner, "hubbot", "✅ 확인 · 바로 실행")

    def store(self, answer: int | None, **changes: Any) -> tuple[int, dict[str, Any]]:
        body = {
            "actor": "hubbot", "by": "hubbot", "tool": "send_message_to_bot", "words": WORDS,
            "bot_ids": [self.alpha], "ceo_confirm_message_id": answer, **changes,
        }
        return self.request("POST", "/api/hubbot/rules", body)

    def rules(self) -> list[dict[str, Any]]:
        status, payload = self.request("GET", "/api/hubbot/rules")
        self.assertEqual(status, 200, payload)
        return payload["rules"]

    def told_to_hubbot(self) -> list[dict[str, Any]]:
        status, payload = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200, payload)
        return payload["ask_rules"]

    def test_only_the_owners_press_on_the_card_with_these_words_stores_a_rule(self) -> None:
        other = self.card("다른 일 하기")
        stale = self.card(WORDS, minutes=60 * 25)
        part = self.card(f"{WORDS}와 베타에게 보내기")
        kind = self.card(WORDS, kind="업무 만들어 맡기기")
        bots = self.card(WORDS, bots="알파, 베타")
        none = self.card(WORDS, bots="정하지 않음")
        quoted = self.message("hubbot", self.owner, f"🔎 실행 전 확인이 필요합니다.\n알파에게 전달: 앞으로 묻지 않기: {WORDS}", 1)
        quoted = self.message(self.owner, "hubbot", "네")
        # Nobody's answer, another card, an old card, and bots in every shape.
        for answer, changes in (
            (None, {}),
            (999_999, {}),
            (other, {}),
            (stale, {}),
            (part, {}),
            (kind, {}),
            (bots, {}),
            (none, {}),
            (quoted, {}),
            (self.message(self.alpha, "hubbot", "✅ 확인"), {}),
        ):
            status, payload = self.store(answer, **changes)
            self.assertEqual((status, payload.get("error")), (403, "human_only"), payload)
        answer = self.card(WORDS)
        for actor in (self.alpha, "dashboard", self.owner):
            status, payload = self.store(answer, actor=actor, by=actor)
            self.assertEqual((status, payload.get("error")), (403, "human_only"), payload)
        self.assertEqual(self.rules(), [])

        status, payload = self.store(answer)
        self.assertEqual(status, 201, payload)
        rule = payload["rule"]
        self.assertEqual([bot["name"] for bot in rule["bots"]], ["알파"])
        self.assertEqual((rule["words"], rule["enabled"], rule["used_count"]), (WORDS, True, 0))
        self.assertEqual(
            self.told_to_hubbot(),
            [{"id": rule["id"], "tool": "send_message_to_bot", "words": WORDS, "bot_ids": [self.alpha]}],
        )

    def test_a_bot_on_a_host_is_known_by_the_name_on_the_card(self) -> None:
        host = self.register_host("맥 스튜디오")
        self.sqlite_exec("UPDATE peers SET host_id = ? WHERE id = ?", (host, self.alpha))
        status, context = self.request("GET", "/api/hubbot/internal/context")
        self.assertEqual(status, 200)
        name = next(peer["host_name"] for peer in context["peers"] if peer["id"] == self.alpha)
        self.assertEqual(self.store(self.card(WORDS, bots="알파 (다른 컴퓨터)"))[0], 403)
        status, payload = self.store(self.card(WORDS, bots=f"알파 ({name})"))
        self.assertEqual(status, 201, payload)

    def test_a_rule_holds_no_always_asked_act_and_no_hidden_text(self) -> None:
        for changes in (
            {"tool": "delete_routine"},
            {"tool": "create_custom_skill"},
            {"tool": "run_routine_now"},
            {"tool": "constructor"},
            {"tool": "decide_approval"},
            {"words": "짧다"[:2]},
            {"words": "가" * 161},
            {"words": "수정 요청 보내기 [선택지]"},
            {"words": "수정 요청\u200b 보내기"},
            {"words": "수정 요청을 sk-proj-abcdefghijklmnopqrstuvwxyz0123456789 로 보내기"},
            {"bot_ids": ["nobody-here"]},
            {"bot_ids": [self.owner]},
            {"bot_ids": ["hubbot"]},
            {"bot_ids": [self.create_peer("바깥봇", "external")]},
        ):
            status, payload = self.store(self.card(changes.get("words", WORDS)), **changes)
            self.assertEqual((status, payload.get("error")), (400, "invalid_rule"), changes)
        self.assertEqual(self.rules(), [])

    def test_anyone_may_stop_a_rule_and_only_a_person_starts_or_deletes_it(self) -> None:
        answer = self.card(WORDS)
        status, payload = self.store(answer)
        self.assertEqual(status, 201, payload)
        path = f"/api/hubbot/rules/{payload['rule']['id']}"
        self.request("POST", f"{path}/used", {"actor": "hubbot"})
        self.assertEqual(self.rules()[0]["used_count"], 1)

        self.assertEqual(self.request("POST", "/api/hubbot/rules/0/used", {"actor": "hubbot"})[0], 404)
        status, payload = self.request("PATCH", path, {"actor": "hubbot", "enabled": False})
        self.assertEqual((status, payload["rule"]["enabled"]), (200, False), payload)
        self.assertEqual(self.told_to_hubbot(), [])
        for bot in ("hubbot", self.alpha):
            status, payload = self.request("PATCH", path, {"actor": bot, "enabled": True})
            self.assertEqual((status, payload["error"]), (403, "human_only"), payload)
            status, payload = self.request("DELETE", path, {"actor": bot})
            self.assertEqual((status, payload["error"]), (403, "human_only"), payload)
        # The answer from before it was switched off does not switch it on.
        self.assertEqual(self.store(answer)[0], 403)
        self.assertEqual(self.request("PATCH", path, {"enabled": "yes"})[0], 400)
        self.assertEqual(self.request("PATCH", path, {"enabled": True})[0], 200)
        self.assertEqual(len(self.told_to_hubbot()), 1)
        self.assertEqual(self.request("DELETE", path)[0], 200)
        self.assertEqual(self.request("DELETE", path)[0], 404)
        self.assertEqual(self.rules(), [])

    def test_a_changed_rule_takes_the_place_of_the_old_one(self) -> None:
        _, first = self.store(self.card(WORDS))
        wider = "시험에서 찾은 문제의 수정 요청을 알파나 베타에게 보내기"
        status, second = self.store(self.card(wider, bots="베타, 알파"), words=wider, bot_ids=[self.beta, self.alpha], replaces=first["rule"]["id"])
        self.assertEqual(status, 201, second)
        self.assertEqual([(rule["words"], rule["enabled"]) for rule in self.rules()], [(wider, True), (WORDS, False)])
        # The old words again switch the old rule on, without a second row.
        status, again = self.store(self.card(WORDS))
        self.assertEqual((status, again["rule"]["id"]), (201, first["rule"]["id"]))
        self.assertEqual(len(self.rules()), 2)

    def test_rules_stay_few_enough_to_know(self) -> None:
        for number in range(30):
            words = f"{number}번 일감 묻기"
            status, payload = self.store(self.card(words), words=words)
            self.assertEqual(status, 201, payload)
        status, payload = self.store(self.card(WORDS))
        self.assertEqual((status, payload["error"]), (409, "rule_limit"), payload)
        first = f"/api/hubbot/rules/{self.rules()[0]['id']}"
        self.request("PATCH", first, {"enabled": False})
        self.assertEqual(self.store(self.card(WORDS))[0], 201)
        status, payload = self.request("PATCH", first, {"enabled": True})
        self.assertEqual((status, payload["error"]), (409, "rule_limit"), payload)

    def test_both_sides_know_the_same_kinds_of_act(self) -> None:
        source = (REPO_ROOT / "broker/ask_rules.ts").read_text(encoding="utf-8")
        kinds = dict(re.findall(r'^  ([a-z_]+): "(.+)",$', source, re.M))
        rust = RUST.read_text(encoding="utf-8").replace("APPROVAL_CARDS", '"approve_request"')
        block = rust.split("COVERABLE", 1)[1].split("];", 1)[0]
        self.assertEqual(set(kinds), set(re.findall(r'"([a-z_]+)"', block)))
        self.assertEqual(kinds, dict(re.findall(r'"([a-z_]+)" => "(.+)",', rust)))


class AskRuleModel(MockLLMServer):
    """HubBot tells the bot the next of `texts`; side questions get `verdicts`."""

    def __init__(self, bot: str, texts: list[str], verdicts: dict[str, dict[str, Any]]) -> None:
        super().__init__()
        self.bot, self.texts, self.verdicts = bot, texts, verdicts
        self.asked: list[str] = []
        self.responses = self  # type: ignore[assignment]

    def __bool__(self) -> bool:
        return True

    def pop(self, _index: int) -> dict[str, Any]:
        prompt = json.dumps(self.requests[-1], ensure_ascii=False)
        for tag, verdict in self.verdicts.items():
            if tag in prompt and "JSON 객체 하나만 출력하세요" in prompt:
                self.asked.append(tag)
                return _openai_text(json.dumps(verdict, ensure_ascii=False))
        if '"role": "tool"' in prompt or not self.texts:
            return _openai_text("처리했습니다.")
        return _openai_tool_call("call", "send_message_to_bot", {"bot_id": self.bot, "text": self.texts.pop(0)})


@unittest.skipIf(HUBBOT_BIN is None, "peers-hubbot binary not built")
class HubBotAskRulesTogetherTests(HubBotOpsTestCase):
    def test_from_the_second_yes_to_work_without_a_card(self) -> None:
        """The hub and HubBot together: propose, accept, keep, switch off."""
        owner = self.create_peer("대표", "human")
        alpha = self.create_peer("알파")
        host = self.register_host("맥 스튜디오")
        self.sqlite_exec("UPDATE peers SET host_id = ? WHERE id = ?", (host, alpha))
        texts = ["제목 오타를 고쳐 주세요", "표가 잘리는 문제를 고쳐 주세요", "맺음말 띄어쓰기를 고쳐 주세요", "그림 순서를 바로잡아 주세요"]
        model = AskRuleModel(alpha, list(texts), {
            "승인한 카드": {"offer": True, "words": WORDS},
            "<규칙>": {"beyond": [], "rule": 1, "always_asks": False},
        })
        self.addCleanup(model.close)
        status, payload = self.put_config({"provider": "openai", "auth_type": "api_key", "api_key": "k", "model": "m", "base_url": model.base_url})
        self.assertEqual(status, 200, payload)

        def sent() -> list[str]:
            return [row[0] for row in self.sqlite_all("SELECT text FROM messages WHERE to_id = ? ORDER BY id", (alpha,))]

        def press(card: dict[str, Any]) -> dict[str, Any]:
            _, answer = self.request("POST", "/api/messages", {
                "from_id": owner, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "✅ 확인 · 바로 실행", "reply_to_id": card["id"]})
            return self.wait_hub_reply(answer["id"], timeout=15)

        for text in ("첫 오타도 전해 줘", "표도 전해 줘"):
            card = self.ask_hubbot(owner, text, timeout=15)
            self.assertIn("실행 전 확인이 필요합니다", card["text"])
            press(card)
        self.assertEqual(len(sent()), 2)
        offer = _wait_for(
            lambda: next((m for m in self.messages() if m["from_id"] == "hubbot" and "앞으로 묻지 않기" in m["text"]), None),
            timeout=15, description="a proposed rule")
        self.assertIn("대상 봇: 알파 (맥 스튜디오)", offer["text"])
        self.assertIn("묻지 않고 하겠습니다", press(offer)["text"])
        _, listed = self.request("GET", "/api/hubbot/rules")
        self.assertEqual([(rule["words"], rule["enabled"]) for rule in listed["rules"]], [(WORDS, True)])

        done = self.ask_hubbot(owner, "맺음말도 전해 줘", timeout=15)
        self.assertNotIn("실행 전 확인이 필요합니다", done["text"])
        self.assertEqual(len(sent()), 3)
        self.assertIn("맺음말", sent()[-1])
        self.assertIn("<규칙>", model.asked)

        self.assertEqual(self.request("PATCH", f"/api/hubbot/rules/{listed['rules'][0]['id']}", {"enabled": False})[0], 200)
        asked = self.ask_hubbot(owner, "그림도 전해 줘", timeout=15)
        self.assertIn("실행 전 확인이 필요합니다", asked["text"])
        self.assertEqual(len(sent()), 3)

    def test_approved_cards_become_a_rule_that_answers_the_next(self) -> None:
        """The hub and HubBot together, for HubBot's own cards that run an act."""
        owner = self.create_peer("대표", "human")
        alpha = self.create_peer("알파")
        words = "담당 봇이 마쳤다고 보고한 조사 업무를 완료로 바꾸기"
        tasks = [int(self.create_task(f"{what} 조사", [alpha])["id"]) for what in ("시장", "장비 가격", "경쟁사", "교육 자료")]
        model = CardModel(tasks, {
            "같은 종류의 요청이": {"same": list(range(1, 9)), "offer": True, "words": words},
            "봇이 올린 승인 요청(request)이": {
                "choice": "완료로 바꾸기", "acts": ["업무를 완료로 바꾸기"], "things": ["조사 업무"], "later": False,
                "beyond": [], "rule": 1, "always_asks": False},
        })
        self.addCleanup(model.close)
        status, payload = self.put_config({"provider": "openai", "auth_type": "api_key", "api_key": "k", "model": "m", "base_url": model.base_url})
        self.assertEqual(status, 200, payload)

        def ask() -> tuple[int, str, str | None]:
            """HubBot raises its next card."""
            known = self.sqlite_all("SELECT COALESCE(MAX(id), 0) FROM human_approvals", ())[0][0]
            self.ask_hubbot(owner, "끝난 업무를 정리해 줘", timeout=15)
            row = _wait_for(lambda: self.sqlite_all("SELECT id FROM human_approvals WHERE id > ?", (known,)), description="a card")
            return int(row[0][0])

        def state(card: int) -> tuple[str, str | None]:
            return self.sqlite_all("SELECT status, by_setting FROM human_approvals WHERE id = ?", (card,))[0]

        def is_done(task: int) -> bool:
            return self.sqlite_all("SELECT status FROM tasks WHERE id = ?", (task,))[0][0] == "done"

        for task in tasks[:2]:
            status, payload = self.request("POST", f"/api/approvals/{ask()}/decide", {
                "decision": "approved", "selected_option": "완료로 바꾸기", "decided_by": owner})
            self.assertEqual(status, 200, payload)
            _wait_for(lambda task=task: is_done(task), timeout=15, description="the card to run its act")
        offer = _wait_for(
            lambda: next((m for m in self.messages() if m["from_id"] == "hubbot" and "앞으로 묻지 않기" in m["text"]), None),
            timeout=40, description="a proposed rule")
        for part in (words, "일의 종류: 승인 카드 승인하기", "대상 봇: 허브봇", "2번 승인하셔서"):
            self.assertIn(part, offer["text"])
        # Nothing goes by itself before the owner's yes.
        before = ask()
        _, answer = self.request("POST", "/api/messages", {
            "from_id": owner, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "✅ 확인 · 바로 실행", "reply_to_id": offer["id"]})
        self.assertIn("묻지 않고 하겠습니다", self.wait_hub_reply(answer["id"], timeout=15)["text"])
        after = ask()
        _wait_for(lambda: state(after)[0] == "approved", timeout=20, description="the next card to go")
        _wait_for(lambda: is_done(tasks[3]), timeout=15, description="its act to run")
        self.assertEqual((state(after)[1], state(before), is_done(tasks[2])), ("ask_rule:1", ("pending", None), False))
        # A card of another bot says the same, and still asks.
        status, payload = self.request("POST", "/api/approvals", {
            "requester_id": alpha, "title": "교육 자료 조사 완료 확인", "summary": "마쳤다고 보고했습니다.", "options": ["완료로 바꾸기", "보류"]})
        self.assertEqual(status, 201, payload)
        time.sleep(1.5)
        self.assertEqual(state(payload["approval"]["id"]), ("pending", None))


class CardModel(AskRuleModel):
    """HubBot raises a card that closes the next of `tasks`."""

    def __init__(self, tasks: list[int], verdicts: dict[str, dict[str, Any]]) -> None:
        super().__init__("", [], verdicts)
        self.tasks = list(tasks)

    def pop(self, index: int) -> dict[str, Any]:
        last = self.requests[-1]["messages"][-1]
        if last.get("role") != "user" or "끝난 업무를 정리해 줘" not in json.dumps(last, ensure_ascii=False):
            return super().pop(index)
        task = self.tasks.pop(0)
        act = {"option": "완료로 바꾸기", "tool": "update_task",
               "args": {"task_id": task, "status": "done", "evidence": "담당 봇의 완료 보고"}}
        return _openai_tool_call("call", "create_decision_card", {
            "title": f"업무 #{task} 완료 확인", "summary": "담당 봇이 마쳤다고 보고했습니다.",
            "options": ["완료로 바꾸기", "보류"], "on_approve_json": json.dumps([act], ensure_ascii=False)})
