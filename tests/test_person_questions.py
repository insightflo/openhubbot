"""A decision that waits for a person is asked until it has an answer.

The first class drives broker/person_questions.ts with its own clock, because
most of the rules are about days. The second talks to a real broker with a mock
HubBot engine. Bot names and records here are arbitrary: it must work on any hub.
"""

from __future__ import annotations

import json
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from tests.test_broker_aliases import REPO_ROOT
from tests.test_hubbot_ops import HubBotOpsTestCase, _wait_for

HARNESS = r"""
import { Database } from "bun:sqlite";
import { ackBriefingItems, dropPendingBriefingItem, enqueueBriefingItem, ensureHubBotBriefingSchema, listPendingBriefingItems } from "./broker/hubbot_briefing.ts";
import { createPersonQuestions, ensurePersonQuestionSchema } from "./broker/person_questions.ts";

const HOUR = 3_600_000, DAY = 24 * HOUR;
const db = new Database(":memory:");
ensureHubBotBriefingSchema(db);
ensurePersonQuestionSchema(db);
db.run("CREATE TABLE shared_states (id INTEGER PRIMARY KEY, topic_key TEXT, topic TEXT, bot_id TEXT, status TEXT DEFAULT 'in_progress', summary TEXT, next_action TEXT DEFAULT '', needs_ceo_decision INTEGER DEFAULT 1, task_id INTEGER, superseded_by INTEGER, poison_flagged INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT)");
db.run("CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, status TEXT, latest_update TEXT, status_changed_at TEXT)");
db.run("CREATE TABLE messages (id INTEGER PRIMARY KEY, from_id TEXT, from_kind TEXT, text TEXT, sent_at TEXT, room_id TEXT, reply_to_id INTEGER, unanswered_cleared_at TEXT)");
db.run("CREATE TABLE bot_schedules (id INTEGER PRIMARY KEY, bot_id TEXT, task_id INTEGER, title TEXT, why TEXT, details TEXT, status TEXT DEFAULT 'pending', source TEXT, scheduled_at TEXT, created_at TEXT)");
db.run("CREATE TABLE human_approvals (id INTEGER PRIMARY KEY, requester_id TEXT, title TEXT, summary TEXT, status TEXT DEFAULT 'pending', selected_option TEXT, decision_note TEXT, vault_lease_meta_json TEXT, created_at TEXT, decided_at TEXT, replaced_by INTEGER)");

const iso = (ms) => new Date(ms).toISOString();
// 10:00 UTC, the hour of the daily briefing. The hub's time zone is UTC here.
const START = Date.parse("2031-03-03T10:00:00Z");
let now = START;
let briefing = true;
let answer = () => null;
const log = { looks: [], told: [], rang: [], cancelled: [] };
const settings = { tickMs: 1000, settleMs: 0, ring: true };
const q = createPersonQuestions({
  db, hubId: "default", isReady: () => true,
  read: async (look) => { log.looks.push(look); const items = answer(look); return items; },
  peerLabel: (id) => id, isBot: (id) => id.startsWith("bot"), humanIds: () => ["owner"], timeZone: () => "UTC",
  toUtc: (day, clock) => iso(Date.parse(`${day}T${clock}:00Z`)), redact: (text) => text.replaceAll("SECRET", "***"),
  openCard: (card) => Number(db.run("INSERT INTO human_approvals (requester_id, title, summary, created_at) VALUES (?, ?, ?, ?)", [card.botId, card.title, card.summary, iso(now)]).lastInsertRowid),
  cancelCard: (id) => { log.cancelled.push(id); db.run("UPDATE human_approvals SET status = 'cancelled' WHERE id = ?", [id]); },
  clearMark: (id, next) => db.run("UPDATE shared_states SET needs_ceo_decision = 0, next_action = COALESCE(?, next_action) WHERE id = ?", [next ?? null, id]),
  tellBot: (bot, text) => { log.told.push({ bot, text }); },
  mayLeaveToBots: async () => true,
  ring: (text) => { log.rang.push(text); return 9000 + log.rang.length; },
  queueBriefing: (item) => enqueueBriefingItem(db, { kind: "approval_mention", priority: 10, bot_id: item.botId, title: item.title, summary: item.summary, dedup_key: item.key, expires_at: item.expiresAt }, now),
  dropBriefing: (key) => dropPendingBriefingItem(db, key),
  nextBriefingAt: () => briefing ? START + Math.ceil((now + 1 - START) / DAY) * DAY : null,
  homeRoomId: "direct:hubbot", settings,
});
const ask = (title, more = {}) => ({ verdict: "ask", ref: "mark", quote: "", same_as: "", title, question: `${title}할까요?`, situation: "정해야 다음으로 갑니다.", options: [], recommend: "", reason: "", due: "", due_quote: "", ...more });
const mark = (topic, more = {}) => {
  const row = { topic_key: topic, topic, bot_id: "bot1", summary: `${topic} 결정 대기`, created_at: iso(now), updated_at: iso(now), ...more };
  return Number(db.run(`INSERT INTO shared_states (${Object.keys(row).join(", ")}) VALUES (${Object.keys(row).map(() => "?").join(", ")})`, Object.values(row)).lastInsertRowid);
};
let sayId = 0;
const say = (text, room = "direct:hubbot", reply = null) => db.run("INSERT INTO messages (id, from_id, text, sent_at, room_id, reply_to_id) VALUES (?, 'owner', ?, ?, ?, ?)", [++sayId, text, iso(now), room, reply]);
const tick = async (times = 1) => { for (let i = 0; i < times; i++) await q.tick(now); };
/** The daily briefing: what it asked and what code added. */
let posts = 100;
const brief = () => {
  q.intoBriefing(now);
  const items = listPendingBriefingItems(db, { now }).items;
  const note = q.briefingNote();
  const keys = items.map((item) => item.dedup_key);
  ackBriefingItems(db, { ids: items.map((item) => item.id), messageId: ++posts, now });
  q.wasShown(keys, posts, now);
  if (note) q.noteWasShown(now);
  return { titles: items.map((item) => item.title), summaries: items.map((item) => item.summary), note };
};
const rows = () => db.query("SELECT * FROM person_questions ORDER BY id").all();
const out = (value) => console.log(JSON.stringify(value));
// The clock of the module is the one of the test.
Date.now = () => now;
"""


class QuestionRules(unittest.TestCase):
    def run_js(self, script: str) -> Any:
        proc = subprocess.run(["bun", "-e", HARNESS + script], cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, f"bun failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        return json.loads(proc.stdout.strip().splitlines()[-1])

    def test_a_mark_is_asked_again_until_it_is_answered(self) -> None:
        data = self.run_js("""
answer = () => [ask("부스 신청", { options: ["신청", "안 함"], recommend: "신청", reason: "자리가 곧 참" })];
const id = mark("부스");
await tick(2);
const days = [];
for (let day = 0; day < 9; day++) { now = START + day * DAY; const post = brief(); if (post.titles.length) days.push([day, ...post.summaries]); }
const card = db.query("SELECT * FROM human_approvals").all();
db.run("UPDATE human_approvals SET status = 'approved', selected_option = '신청', decided_at = ?", [iso(now)]);
await tick();
now += DAY;
out({ days, cards: card.length, asker: card[0].requester_id, after: brief(), state: rows()[0].state, row: db.query("SELECT * FROM shared_states WHERE id = ?").get(id), looks: log.looks.length, cancelled: log.cancelled });
""")
        self.assertEqual([day[0] for day in data["days"]], [0, 2, 6])
        self.assertIn("추천: 신청 (자리가 곧 참).", data["days"][0][1])
        self.assertIn("2번째 여쭙니다.", data["days"][1][1])
        self.assertEqual((data["cards"], data["asker"]), (1, "bot1"), "one card, and its answer goes to the bot that waits")
        self.assertEqual(data["after"], {"titles": [], "summaries": [], "note": ""})
        self.assertEqual(data["state"], "answered")
        self.assertEqual(data["row"]["needs_ceo_decision"], 0)
        self.assertIn("부스 신청 → 승인, 신청", data["row"]["next_action"])
        self.assertEqual(data["cancelled"], [])

    def test_the_rest_waits_its_turn_and_is_counted(self) -> None:
        data = self.run_js("""
answer = (look) => [ask(look.mark.topic, look.mark.topic === "급한 일" ? { due: "2031-03-04 08:00", due_quote: "3월 4일 08:00" } : {})];
now = START - HOUR;
for (let i = 1; i <= 7; i++) { mark(`일 ${i}`, { created_at: iso(now - (20 - i) * HOUR) }); }
mark("급한 일", { summary: "3월 4일 08:00까지 결정" });
await tick(8);
now = START;
const first = brief();
await tick();
now += DAY;
out({ first, second: brief(), rang: log.rang });
""")
        self.assertEqual(data["first"]["titles"][0], "[승인 #1] 급한 일")
        self.assertEqual([title.split("] ")[1] for title in data["first"]["titles"][1:]], ["일 1", "일 2", "일 3", "일 4"])
        self.assertIn("여쭐 것이 3건 더 있습니다.", data["first"]["note"])
        self.assertEqual([title.split("] ")[1] for title in data["second"]["titles"]], ["일 5", "일 6", "일 7"])
        self.assertIn("기한이 지나 닫은 것: 급한 일", data["second"]["note"])
        self.assertEqual(data["rang"], [], "the briefing said it already")

    def test_without_an_answer_it_is_named_now_and_then_and_never_closed(self) -> None:
        data = self.run_js("""
answer = () => [ask("도메인 이름")];
mark("도메인");
await tick(2);
const seen = [];
for (let day = 0; day <= 60; day++) {
  now = START + day * DAY;
  const post = brief();
  if (post.titles.length) seen.push([day, "asked"]);
  if (post.note) seen.push([day, post.note]);
}
out({ seen, state: rows()[0].state, card: db.query("SELECT status FROM human_approvals").get().status, told: log.told });
""")
        self.assertEqual([day for day, what in data["seen"] if what == "asked"], [0, 2, 6, 13])
        named = [day for day, what in data["seen"] if what != "asked"]
        self.assertEqual(named, [27, 41, 55])
        self.assertIn("아직 답을 기다리는 것: 도메인 이름", data["seen"][-1][1])
        self.assertEqual((data["state"], data["card"], data["told"]), ("open", "pending", []))

    def test_only_words_of_the_person_from_after_the_question_settle_it(self) -> None:
        data = self.run_js("""
say("로고는 파란색으로 해 줘");
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, status, decided_at, created_at) VALUES (50, 'bot1', '로고 색 승인', '파란색 로고', 'approved', ?, ?)", [iso(now - HOUR), iso(now - DAY)]);
now += HOUR;
const settled = (ref, quote) => ({ verdict: "settled", ref, quote });
const id = mark("로고 색", { summary: "로고 색을 파란색으로 할지 결정 대기" });
// Old words, the bot's own words and invented words: none of these is an answer.
answer = (look) => look.mode === "again" ? [] : [settled("said-1", "파란색으로 해 줘"), settled("approval-50", "승인"), settled("mark", "결정 대기"), ask("로고 색")];
await tick(2);
const before = { rows: rows().map((row) => [row.title, row.state]), look: log.looks[0] };
now += HOUR; say("로고 색은 초록으로 할게");
answer = (look) => [settled(look.person_said.at(-1).ref, "보라색으로")];
await tick();
const invented = rows()[0].state;
now += HOUR; say("로고 색 초록 확정이야");
answer = (look) => [settled(look.person_said.at(-1).ref, "초록 확정")];
await tick();
out({ before, invented, state: rows()[0].state, row: db.query("SELECT * FROM shared_states WHERE id = ?").get(id), told: log.told });
""")
        self.assertEqual(data["before"]["rows"], [["로고 색", "open"]])
        self.assertEqual((data["before"]["look"]["decided"], data["before"]["look"]["person_said"]), ([], []))
        self.assertEqual(data["invented"], "open")
        self.assertEqual(data["state"], "settled")
        self.assertEqual((data["row"]["needs_ceo_decision"], data["row"]["next_action"]), (0, "이미 정해짐: 초록 확정"))
        self.assertEqual([told["bot"] for told in data["told"]], ["bot1"])
        self.assertIn("초록 확정", data["told"][0]["text"])

    def test_a_short_answer_after_the_briefing_is_read(self) -> None:
        data = self.run_js("""
answer = (look) => look.mode === "again" && look.person_said.length ? [{ verdict: "settled", ref: look.person_said[0].ref, quote: "그건 하자" }] : look.mode === "again" ? [] : [ask("부스 신청")];
mark("부스");
await tick(2);
brief();
now += HOUR; say("그건 하자", "direct:hubbot", posts);
await tick();
out({ state: rows()[0].state, cancelled: log.cancelled });
""")
        self.assertEqual(data, {"state": "settled", "cancelled": [1]})

    def test_a_deadline_rings_only_when_the_briefing_would_be_too_late(self) -> None:
        data = self.run_js("""
answer = (look) => [ask(look.mark.topic, { due: look.mark.text.match(/\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}/)?.[0] ?? "", due_quote: look.mark.text.match(/\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}/)?.[0] ?? "" })];
now = START + HOUR;
mark("오늘 밤", { summary: "2031-03-03 22:00까지" });
mark("모레", { summary: "2031-03-05 22:00까지" });
mark("언젠가");
await tick(4);
const day = log.rang.slice();
now = START + 13 * HOUR + 30 * 60_000;
mark("새벽", { summary: "2031-03-04 07:30까지" });
await tick(2);
const night = log.rang.length;
now = START + 21 * HOUR + 60_000;
await tick(2);
const morning = log.rang.length;
settings.ring = false;
mark("또 오늘", { summary: "2031-03-04 09:00까지" });
await tick(2);
out({ day, night, morning, off: log.rang.length, shown: rows().filter((row) => row.title === "오늘 밤").map((row) => [row.state, row.shown_count]) });
""")
        self.assertEqual(len(data["day"]), 1)
        self.assertTrue(data["day"][0].startswith("[결정 필요] 오늘 밤 (승인 #1)\n오늘 밤할까요? 기한: 3월 3일 22:00."), data["day"])
        self.assertEqual((data["night"], data["morning"], data["off"]), (1, 2, 2))
        self.assertEqual(data["shown"], [["expired", 1]])

    def test_a_deadline_brings_it_back_earlier_and_its_end_is_told(self) -> None:
        data = self.run_js("""
answer = () => [ask("행사 참가", { due: "2031-03-10", due_quote: "3월 10일까지" })];
const id = mark("행사", { summary: "3월 10일까지 참가 여부 결정" });
await tick(2);
const days = [];
for (let day = 0; day < 8; day++) { now = START + day * DAY; await tick(); if (brief().titles.length) days.push(day); }
now = START + 8 * DAY; await tick();
const post = brief();
now += DAY;
out({ days, post, next: brief().note, told: log.told, cancelled: log.cancelled, row: db.query("SELECT * FROM shared_states WHERE id = ?").get(id) });
""")
        self.assertEqual(data["days"], [0, 2, 5, 7])
        self.assertEqual(data["post"]["note"], "답을 받지 못한 채 기한이 지나 닫은 것: 행사 참가.")
        self.assertEqual((data["next"], data["cancelled"]), ("", [1]))
        self.assertEqual(data["told"][0]["bot"], "bot1")
        self.assertIn("승인된 것이 아니니 진행하지 말고", data["told"][0]["text"])
        self.assertEqual(data["row"]["needs_ceo_decision"], 0)

    def test_a_deadline_nobody_wrote_is_not_believed(self) -> None:
        data = self.run_js("""
answer = () => [ask("행사 참가", { due: "2031-03-04 12:00", due_quote: "3월 4일까지" })];
mark("행사");
await tick(2);
out(rows().map((row) => row.due_at));
""")
        self.assertEqual(data, [""])

    def test_the_same_question_is_open_once(self) -> None:
        data = self.run_js("""
answer = (look) => look.open_questions.length ? [{ verdict: "same", same_as: look.open_questions[0].id }] : [ask("부스 신청")];
mark("부스");
await tick(2);
mark("행사 부스", { bot_id: "bot2" });
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, created_at) VALUES (70, 'bot3', '항공권', '항공권 결제', ?)", [iso(now)]);
await tick(1);
answer = (look) => [{ verdict: "same", same_as: "card-70" }];
const flight = mark("항공권", { bot_id: "bot2" });
await tick(1);
const open = rows().filter((row) => row.state === "open").map((row) => [row.key, row.approval_id]);
db.run("UPDATE human_approvals SET status = 'rejected', decision_note = '비싸', decided_at = ? WHERE id = 70", [iso(now)]);
await tick(1);
out({ open, row: db.query("SELECT * FROM shared_states WHERE id = ?").get(flight), cancelled: log.cancelled });
""")
        self.assertEqual(data["open"], [["ledger:bot1:부스", None], ["ledger:bot2:항공권", 70]])
        self.assertIn("거절, 비싸", data["row"]["next_action"])
        self.assertEqual(data["cancelled"], [], "a bot's own card is its own to take back")

    def test_everyone_who_asked_the_same_hears_the_answer(self) -> None:
        data = self.run_js("""
answer = (look) => look.open_questions.length ? [{ verdict: "same", same_as: look.open_questions[0].id }] : [ask("부스 신청")];
const first = mark("부스"), second = mark("행사 부스 PR #45", { bot_id: "bot2" });
await tick(2);
q.raise({ key: "queue:booth", source: "queue", botId: "bot3", title: "부스 건", summary: "부스 신청 여부" }, now);
await tick();
const open = rows().filter((row) => row.state === "open").length;
now = START + 60_000; brief();
db.run("UPDATE human_approvals SET status = 'approved', decided_at = ?", [iso(now)]);
await tick(3);
out({ open, marks: db.query("SELECT needs_ceo_decision AS n FROM shared_states").all().map((row) => row.n), told: log.told.map((one) => one.bot), text: log.told[0]?.text, states: rows().map((row) => row.state) });
""")
        self.assertEqual((data["open"], data["marks"], sorted(data["told"])), (1, [0, 0], ["bot2", "bot3"]))
        self.assertIn("승인", data["text"])
        self.assertEqual(data["states"], ["answered", "settled", "settled"])

    def test_a_card_laid_down_too_early_is_taken_back_and_a_bots_card_never(self) -> None:
        data = self.run_js("""
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, created_at) VALUES (70, 'bot3', '항공권', '항공권 결제', ?)", [iso(now)]);
q.raise({ key: "queue:flight", source: "queue", botId: "bot1", title: "항공권", summary: "살지 여쭙니다" }, now);
brief();
answer = () => [{ verdict: "same", same_as: "card-70" }];
await tick();
const after = rows()[0];
q.settle("queue:flight", "풀림", now);
out({ card: [after.approval_id, after.own_card], cancelled: log.cancelled });
""")
        self.assertEqual(data, {"card": [70, 0], "cancelled": [71]})

    def test_a_yes_to_something_else_settles_nothing(self) -> None:
        data = self.run_js("""
answer = (look) => look.mode === "again" ? look.decided.concat(look.person_said).map((row) => ({ verdict: "settled", ref: row.ref, quote: "승인" })) : [ask("도메인 구매")];
mark("도메인");
await tick(2);
now = START; brief();
now += HOUR;
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, status, decided_at, created_at) VALUES (50, 'bot1', '서버 재시작', '점검', 'approved', ?, ?)", [iso(now), iso(now)]);
say("응 승인", "direct:bot1"); say("승인할게");
db.run("INSERT INTO messages (id, from_id, text, sent_at, room_id, unanswered_cleared_at) VALUES (99, 'owner', '✅ [승인 완료 #50] 도메인', ?, 'direct:bot1', ?)", [iso(now), iso(now)]);
now = START + 2 * DAY; brief();
const looks = log.looks.length;
now -= 30 * 60_000; now += DAY * 4 - HOUR * 0; await tick(3);
out({ state: rows()[0].state, seen: log.looks.filter((look) => look.mode === "again").flatMap((look) => look.decided.concat(look.person_said)) });
""")
        self.assertEqual(data, {"state": "open", "seen": []})

    def test_words_that_stand_everywhere_tie_nothing_together(self) -> None:
        data = self.run_js("""
answer = (look) => look.mode === "again" ? look.decided.concat(look.person_said).map((row) => ({ verdict: "settled", ref: row.ref, quote: "확인" })) : [ask("일정에 올릴지 확인: 행사 등록 승인 여부")];
mark("행사 등록 승인 여부 확인");
await tick(2); brief();
now += HOUR;
say("확인했어, 승인"); say("일정 확인", "direct:bot1"); say("행사장 앞이야. 확인");
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, status, decided_at, created_at) VALUES (50, 'bot1', '서버 재시작 승인 요청', '일정 확인 필요', 'approved', ?, ?)", [iso(now), iso(now)]);
now += HOUR; await tick(2);
const seen = log.looks.at(-1);
out({ state: rows()[0].state, said: seen.person_said, decided: seen.decided });
""")
        self.assertEqual(data["state"], "open", "a bare word is no answer, even beside a word of the question")
        self.assertEqual(([row["text"] for row in data["said"]], data["decided"]), (["행사장 앞이야. 확인"], []))

    def test_what_ended_during_the_look_is_read_again(self) -> None:
        data = self.run_js("""
answer = () => [ask("부스 신청")];
mark("부스");
await tick(2); brief();
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, created_at) VALUES (70, 'bot3', '항공권', '항공권 결제', ?)", [iso(now)]);
mark("행사 부스", { bot_id: "bot2" });
q.raise({ key: "queue:flight", source: "queue", botId: "bot2", title: "항공권 건", summary: "살지 여쭙니다" }, now);
answer = (look) => {
  if (look.mark.topic === "항공권 건" && look.open_questions.some((one) => one.id === "card-70")) { db.run("UPDATE human_approvals SET status = 'approved', decided_at = ? WHERE id = 70", [iso(now + 1)]); return [{ verdict: "same", same_as: "card-70" }]; }
  if (look.mark.topic === "행사 부스" && look.open_questions.some((one) => one.id === "question-1")) { q.settle("ledger:bot1:부스", "풀림", now); return [{ verdict: "same", same_as: "question-1" }]; }
  return [ask(look.mark.topic)];
};
await tick(6);
out(rows().map((row) => [row.title, row.state, row.follows, row.approval_id === 70]));
""")
        self.assertEqual(data, [["부스 신청", "settled", None, False], ["항공권 건", "open", None, False], ["행사 부스", "open", None, False]])

    def test_a_record_that_changed_under_the_answer_is_read_not_wiped(self) -> None:
        data = self.run_js("""
answer = () => [ask("부스 신청")];
const id = mark("부스");
await tick(2); brief();
db.run("UPDATE shared_states SET summary = '이번엔 숙소도 정해야 함', updated_at = ? WHERE id = ?", [iso(now), id]);
db.run("UPDATE human_approvals SET status = 'approved', decided_at = ?", [iso(now)]);
answer = () => [ask("숙소 예약")];
await tick(1);
out({ rows: rows().map((row) => [row.title, row.state]), needs: db.query("SELECT needs_ceo_decision AS n FROM shared_states").get().n });
""")
        self.assertEqual(data, {"rows": [["부스 신청", "answered"], ["숙소 예약", "open"]], "needs": 1})

    def test_a_short_deadline_in_the_queue_is_still_asked(self) -> None:
        data = self.run_js("""
enqueueBriefingItem(db, { kind: "approval_mention", priority: 10, title: "내일까지", summary: "내일까지 정할 일", dedup_key: "soon", expires_at: now + 30 * HOUR }, now);
out({ post: brief().titles, due: rows()[0].due_at });
""")
        self.assertEqual(data, {"post": ["[승인 #1] 내일까지"], "due": "2031-03-04T16:00:00.000Z"})

    def test_more_ended_ones_than_a_line_holds_are_named_later(self) -> None:
        data = self.run_js("""
for (let i = 1; i <= 6; i++) q.raise({ key: `m${i}`, source: "module", botId: null, title: `일 ${i}`, summary: "x", dueAt: iso(now + HOUR), ready: { question: "할까요?" } }, now);
now += 2 * HOUR; briefing = true;
const first = brief().note; now += DAY; const second = brief().note; now += DAY;
out([first, second, brief().note]);
""")
        self.assertIn("일 1, 일 2, 일 3, 일 4 외 2건", data[0])
        self.assertIn("일 5, 일 6.", data[1])
        self.assertEqual(data[2], "")

    def test_small_choices_stay_with_the_bots(self) -> None:
        data = self.run_js("""
answer = () => [ask("파일 이름", { verdict: "internal", recommend: "날짜로" })];
const id = mark("파일 이름");
await tick(2);
out({ rows: rows().map((row) => row.state), told: log.told, needs: db.query("SELECT needs_ceo_decision AS n FROM shared_states").get().n, post: brief() });
""")
        self.assertEqual((data["rows"], data["needs"]), (["settled"], 0))
        self.assertIn("대표님께 여쭙지 않고", data["told"][0]["text"])
        self.assertEqual(data["post"]["titles"], [])

    def test_a_next_report_without_the_mark_does_not_lose_the_question(self) -> None:
        data = self.run_js("""
answer = () => [ask("부스 신청")];
const first = mark("부스");
await tick(2);
now += HOUR;
const second = mark("부스", { needs_ceo_decision: 0, summary: "부스 자료 준비 중" });
db.run("UPDATE shared_states SET superseded_by = ? WHERE id = ?", [second, first]);
await tick();
const kept = rows()[0].state;
db.run("UPDATE shared_states SET status = 'done' WHERE id = ?", [second]);
await tick();
out({ kept, end: rows()[0].state });
""")
        self.assertEqual(data, {"kept": "open", "end": "settled"})

    def test_a_question_in_the_briefing_queue_is_taken_over(self) -> None:
        data = self.run_js("""
const queue = (key, more = {}) => enqueueBriefingItem(db, { kind: "approval_mention", priority: 10, bot_id: "bot1", title: key, summary: `${key} 여쭙니다.`, dedup_key: key, ...more }, now);
db.run("INSERT INTO tasks (id, title, status) VALUES (5, '자료 정리', 'review')");
queue("schedule-followup:쿠폰", { title: "쿠폰", expires_at: now + 5 * DAY }); queue("이름"); queue("task-review:5", { title: "완료 확인: 자료 정리", source_room_id: "task:5" });
enqueueBriefingItem(db, { kind: "report", title: "보고", dedup_key: "report" }, now);
answer = () => null;
const post = brief();
const known = rows().map((row) => [row.key, row.due_at, row.approval_id]);
now += HOUR;
db.run("UPDATE tasks SET status = 'done', status_changed_at = ? WHERE id = 5", [iso(now)]);
q.settle("queue:이름", "풀림");
await tick();
out({ post, known, states: rows().map((row) => row.state) });
""")
        self.assertEqual({title.split("] ")[-1] for title in data["post"]["titles"]}, {"보고", "쿠폰", "완료 확인: 자료 정리", "이름"})
        self.assertEqual(data["known"], [["queue:schedule-followup:쿠폰", "2031-03-06T10:00:00.000Z", 1], ["queue:이름", "", 2], ["queue:task-review:5", "", None]])
        self.assertEqual(data["states"], ["new", "settled", "settled"])

    def test_a_slot_that_only_wakes_a_bot_becomes_the_question_itself(self) -> None:
        data = self.run_js("""
db.run("INSERT INTO bot_schedules (id, bot_id, title, why, details, source, scheduled_at, created_at) VALUES (3, 'bot1', '대표님께 여쭙기: 구독 갱신', '갱신 여부', '', 'report_followup', ?, ?)", [iso(now + 2 * HOUR), iso(now - DAY)]);
db.run("INSERT INTO bot_schedules (id, bot_id, title, why, details, source, scheduled_at, created_at) VALUES (4, 'bot1', '대표님께 여쭙기: 먼 일', '', '', 'report_followup', ?, ?)", [iso(now + 9 * DAY), iso(now)]);
answer = () => [ask("구독 갱신")];
await tick();
db.run("UPDATE bot_schedules SET status = 'done' WHERE id = 3");
await tick();
out(rows().map((row) => [row.key, row.title, row.state, row.due_at]));
""")
        self.assertEqual(data, [["slot:3", "구독 갱신", "open", "2031-03-10T12:00:00.000Z"]])

    def test_a_card_nobody_pressed_for_a_day_is_brought_up(self) -> None:
        data = self.run_js("""
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, created_at) VALUES (8, 'bot1', '서버 증설', '월 3만 원 더 듭니다.', ?)", [iso(now - 25 * HOUR)]);
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, created_at) VALUES (9, 'bot1', '새 카드', '방금 올림', ?)", [iso(now)]);
const post = brief();
db.run("INSERT INTO human_approvals (id, requester_id, title, summary, created_at) VALUES (10, 'bot1', '서버 증설', '월 3만 원 더 듭니다.', ?)", [iso(now)]);
db.run("UPDATE human_approvals SET status = 'cancelled', replaced_by = 10 WHERE id = 8");
await tick();
out({ post, looks: log.looks.length, row: rows().map((row) => [row.state, row.approval_id]) });
""")
        self.assertEqual(data["post"]["titles"], ["[승인 #8] 서버 증설"])
        self.assertEqual(data["looks"], 0)
        self.assertEqual(data["row"], [["open", 10]], "the card that took over carries the question on")

    def test_no_answer_from_the_model_never_means_silence(self) -> None:
        data = self.run_js("""
answer = () => null;
mark("비밀 SECRET 부스", { next_action: "대표님이 부스 신청 여부를 정해야 함" });
q.raise({ key: "queue:hall", source: "queue", botId: "bot2", title: "강연장", summary: "빌릴지 여쭙니다" }, now);
const seen = [];
for (let i = 0; i < 20; i++) { await tick(); now += 30 * 60_000; if (i === 9) seen.push(...rows().map((row) => [row.title, row.question, row.state])); }
answer = (look) => [ask(`${look.mark.topic} 신청`)];
await tick(); now += 2 * HOUR; await tick(4);
out({ seen, rows: rows().map((row) => [row.title, row.question, row.state]), others: log.looks.at(-1).open_questions.map((one) => one.title) });
""")
        self.assertEqual(data["seen"], [["강연장", "", "open"], ["비밀 *** 부스", "대표님이 부스 신청 여부를 정해야 함", "open"]])
        self.assertEqual(sorted(data["rows"]), [["강연장 신청", "강연장 신청할까요?", "open"], ["비밀 *** 부스 신청", "비밀 *** 부스 신청할까요?", "open"]], "better words replace the raw ones, once")
        self.assertNotIn("비밀 *** 부스", data["others"], "a question is not compared with its own raw form")

    def test_a_failed_look_before_the_briefing_is_tried_again(self) -> None:
        data = self.run_js("""
answer = () => [ask("부스 신청")];
now = START - 20 * HOUR; mark("부스"); await tick(2);
now += HOUR; say("부스 신청은 하지 말자", "group:other"); 
let failures = 2;
answer = (look) => look.mode === "again" ? failures-- > 0 ? null : [{ verdict: "settled", ref: look.person_said[0].ref, quote: "하지 말자" }] : [];
now = START - 50 * 60_000;
for (let i = 0; i < 40; i++) { await tick(); now += 60_000; }
now = START;
out({ asked: brief().titles, row: rows()[0].state, looks: log.looks.length });
""")
        self.assertEqual(data, {"asked": [], "row": "settled", "looks": 4})

    def test_a_used_up_day_still_reads_what_is_about_to_be_shown(self) -> None:
        data = self.run_js("""
answer = () => [ask("부스 신청")];
now = START - 20 * HOUR; mark("부스"); await tick(2);
for (let i = 0; i < 80; i++) db.run("INSERT INTO person_question_looks (hub_id, at, key, ok) VALUES ('default', ?, 'x', 1)", [iso(now)]);
mark("다른 일", { created_at: iso(now + 1) });
db.run("INSERT INTO human_approvals (requester_id, title, summary, status, selected_option, created_at, decided_at) VALUES ('bot2', '부스 신청', '부스 신청할지', 'approved', '신청', ?, ?)", [iso(now), iso(now + HOUR)]);
answer = (look) => look.mode === "again" ? [{ verdict: "settled", ref: look.decided[0].ref, quote: "승인, 신청" }] : [ask(look.mark.topic)];
now = START - 2 * HOUR; await tick(3);
const before = log.looks.length;
now = START - 30 * 60_000; await tick(3);
now = START;
out({ before, after: log.looks.length, asked: brief().titles, states: rows().map((row) => row.state) });
""")
        self.assertEqual(data, {"before": 1, "after": 2, "asked": ["[승인 #2] 다른 일"], "states": ["settled", "open"]}, "what nobody could read is asked as it stands")

    def test_a_model_that_is_down_does_not_use_up_the_day(self) -> None:
        data = self.run_js("""
answer = () => null;
for (let i = 1; i <= 12; i++) mark(`일 ${i}`);
for (let i = 0; i < 180; i++) { await tick(); now += 60_000; }
const down = log.looks.length;
answer = (look) => [ask(look.mark.topic)];
now += HOUR; await tick(13);
out({ down, worded: rows().filter((row) => row.question.endsWith("할까요?")).length });
""")
        self.assertLess(data["down"], 12)
        self.assertEqual(data["worded"], 12)

    def test_a_record_in_its_own_words_is_checked_before_the_briefing_and_reworded_later(self) -> None:
        data = self.run_js("""
answer = () => null;
now = START - 20 * HOUR; mark("부스");
for (let i = 0; i < 8; i++) { await tick(); now += 30 * 60_000; }
const raw = rows()[0].question;
answer = (look) => look.mode === "again" ? null : [ask(look.mark.topic)];
db.run("UPDATE person_question_marks SET next_at = ?", [iso(START + HOUR)]);
now = START - 50 * 60_000; const before = log.looks.length;
for (let i = 0; i < 50; i++) { await tick(); now += 60_000; }
const again = log.looks.length - before;
now = START + 2 * HOUR; await tick(2);
out({ raw, again, after: rows().map((row) => [row.question, row.state]) });
""")
        self.assertEqual(data["raw"], "부스 결정 대기")
        self.assertIn(data["again"], range(2, 7), "a failed look is tried again, not every minute")
        self.assertEqual(data["after"], [["부스할까요?", "open"]])

    def test_new_words_in_a_record_start_afresh(self) -> None:
        data = self.run_js("""
answer = () => null;
mark("부스");
for (let i = 0; i < 3; i++) { await tick(); now += HOUR; }
db.run("UPDATE shared_states SET summary = '숙소도 정해야 함', updated_at = ?", [iso(now)]);
await tick();
out({ rows: rows().length, mark: db.query("SELECT attempts FROM person_question_marks").get().attempts });
""")
        self.assertEqual(data, {"rows": 0, "mark": 1})

    def test_the_briefing_asks_what_nobody_could_read(self) -> None:
        data = self.run_js("""
answer = () => null;
now = START - 3 * HOUR;
for (let i = 1; i <= 3; i++) mark(`일 ${i}`);
await tick(5);
now = START - 10 * 60_000; mark("방금 적힌 일");
now = START;
const first = brief();
answer = (look) => [ask(look.mark.topic)];
now += 5 * HOUR; await tick(8);
out({ first: first.titles, open: rows().filter((row) => row.state === "open").map((row) => row.title).sort() });
""")
        self.assertEqual([title.split("] ")[1] for title in data["first"]], ["일 1", "일 2", "일 3"])
        self.assertEqual(data["open"], ["방금 적힌 일", "일 1", "일 2", "일 3"], "nobody's words double a question that was shown")

    def test_off_means_nothing_is_touched(self) -> None:
        data = self.run_js("""
const off = createPersonQuestions({ db, hubId: "default", settings: { tickMs: 0, settleMs: 0, ring: true } });
mark("부스");
off.intoBriefing(now);
await off.tick(now);
out({ on: off.on, raised: off.raise({ key: "x", source: "module", botId: null, title: "x", summary: "x" }), rows: rows().length });
""")
        self.assertEqual(data, {"on": False, "raised": None, "rows": 0})


class EngineMock:
    def __init__(self) -> None:
        self.looks: list[dict[str, Any]] = []
        self.answer: Callable[[dict[str, Any]], list[dict[str, Any]] | None] = lambda _look: []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                return

            def reply(self, payload: dict[str, Any]) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:
                self.reply({"ok": True, "cards": [], "pending": 0, "active": []})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                if self.path == "/internal/person-questions":
                    items = outer.answer(body["look"])
                    outer.looks.append(body["look"])
                    self.reply({"ok": items is not None, "items": items or []})
                else:
                    self.reply({"ok": True, "digested": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class QuestionsOnARealHub(HubBotOpsTestCase):
    def setUp(self) -> None:
        self.engine = EngineMock()
        self.addCleanup(self.engine.close)
        self.env_overrides = {
            "HUBBOT_RUST_URL": self.engine.base_url,
            "PEERS_PERSON_QUESTIONS_TICK_MS": "50",
            "PEERS_PERSON_QUESTIONS_SETTLE_MS": "0",
            "PEERS_PERSON_QUESTIONS_RING": "0",
        }
        super().setUp()
        self.human = self.create_peer("Owner", role="human")
        self.worker = self.create_peer("Worker")
        status, payload = self.put_config({
            "provider": "openai-compat", "base_url": f"{self.engine.base_url}/v1", "model": "mock", "api_key": "sk-test",
            "user_timezone": "Asia/Tokyo",
        })
        self.assertEqual(status, 200, payload)

    def mark(self, topic: str, summary: str) -> int:
        code, payload = self.request("POST", "/api/shared-states", {
            "topic": topic, "bot_id": self.worker, "status": "blocked", "summary": summary, "needs_ceo_decision": True})
        self.assertEqual(code, 201, payload)
        return int(payload["state"]["id"])

    def states(self) -> list[tuple[Any, ...]]:
        return self.sqlite_all("SELECT title, state, shown_count FROM person_questions ORDER BY id")

    def briefing(self) -> tuple[list[dict[str, Any]], str]:
        """What HubBot does at the hour of the briefing: read the queue, post, acknowledge."""
        status, listed = self.request("GET", "/api/hubbot/internal/briefing-items?limit=100&prepare=1")
        self.assertEqual(status, 200, listed)
        status, posted = self.request("POST", "/api/hubbot/internal/post", {"text": "오늘의 브리핑", "daily_briefing": True})
        self.assertEqual(status, 200, posted)
        ids = [item["id"] for item in listed["items"]]
        status, acked = self.request("POST", "/api/hubbot/internal/briefing-items/ack", {"ids": ids, "message_id": posted["message_id"]})
        self.assertEqual((status, acked["acked"]), (200, len(ids)))
        return listed["items"], str(self.sqlite_one("SELECT text FROM messages WHERE id = ?", (posted["message_id"],))[0])

    def test_from_the_mark_to_the_answer_that_wakes_the_bot(self) -> None:
        self.engine.answer = lambda look: [{
            "verdict": "ask", "ref": "mark", "quote": "", "same_as": "", "title": "부스 신청", "question": "부스를 신청할까요?",
            "situation": "자리가 곧 찹니다.", "options": ["신청", "안 함"], "recommend": "신청", "reason": "자리가 참", "due": "", "due_quote": ""}]
        ledger = self.mark("행사 부스", "부스 신청 여부 결정 대기")
        _wait_for(lambda: self.states() == [("부스 신청", "open", 0)], description="the question")
        self.assertEqual(self.engine.looks[0]["mark"]["bot"], "Worker")
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM human_approvals")[0], 0, "no card before it is asked")

        items, text = self.briefing()
        self.assertEqual([item["title"] for item in items], ["[승인 #1] 부스 신청"])
        self.assertEqual(items[0]["summary"], "부스를 신청할까요? 추천: 신청 (자리가 참).")
        self.assertEqual(text, "오늘의 브리핑")
        self.assertEqual(self.states(), [("부스 신청", "open", 1)])

        status, listed = self.request("GET", "/api/approvals?status=pending")
        self.assertEqual(status, 200, listed)
        card = listed["approvals"][0]
        self.assertEqual((card["requester_id"], card["options"], card["relay_message_id"]), (self.worker, ["신청", "안 함"], None))
        status, audit = self.request("GET", "/api/hubbot/internal/self-audit")
        self.assertEqual((status, audit["person_questions"]["open"]), (200, 1))

        status, decided = self.request("POST", "/api/approvals/1/decide", {"decision": "approved", "selected_option": "신청", "decided_by": self.human})
        self.assertEqual(status, 200, decided)
        _wait_for(lambda: self.states()[0][1] == "answered", description="the question to close")
        needs, next_action = self.sqlite_one("SELECT needs_ceo_decision, next_action FROM shared_states WHERE id = ?", (ledger,))
        self.assertEqual(needs, 0)
        self.assertIn("부스 신청 → 승인, 신청", next_action)
        room, answer = self.sqlite_one("SELECT room_id, text FROM messages WHERE to_id = ? ORDER BY id DESC LIMIT 1", (self.worker,))
        self.assertEqual(room, f"direct:{self.worker}")
        self.assertIn("부스 신청", answer)
        self.assertEqual(self.briefing()[0], [])

    def test_the_post_says_how_many_wait(self) -> None:
        self.engine.answer = lambda look: [{"verdict": "ask", "ref": "mark", "title": look["mark"]["topic"], "question": "할까요?"}]
        for number in range(7):
            self.mark(f"일 {number}", "결정 대기")
        _wait_for(lambda: len(self.states()) == 7, description="seven questions")
        items, text = self.briefing()
        self.assertEqual(len(items), 5)
        self.assertEqual(text, "오늘의 브리핑\n\n여쭐 것이 2건 더 있습니다. 다음 브리핑에서 차례로 여쭙겠습니다.")

    def test_only_the_briefing_itself_puts_questions_in_the_queue(self) -> None:
        self.engine.answer = lambda look: [{"verdict": "ask", "ref": "mark", "title": "이름", "question": "이름을 바꿀까요?"}]
        self.mark("이름", "결정 대기")
        _wait_for(lambda: len(self.states()) == 1, description="the question")
        for query in ("limit=100", "limit=100&prepare=1&hub_id=other"):
            status, listed = self.request("GET", f"/api/hubbot/internal/briefing-items?{query}")
            self.assertEqual((status, listed["items"]), (200, []))
        self.assertEqual(self.sqlite_one("SELECT COUNT(*) FROM human_approvals")[0], 0)

    def test_a_question_that_is_over_takes_its_card_back(self) -> None:
        self.engine.answer = lambda look: [{"verdict": "ask", "ref": "mark", "title": "이름", "question": "이름을 바꿀까요?"}]
        ledger = self.mark("이름", "결정 대기")
        _wait_for(lambda: len(self.states()) == 1, description="the question")
        self.briefing()
        status, payload = self.request("PATCH", f"/api/shared-states/{ledger}", {"needs_ceo_decision": False})
        self.assertEqual(status, 200, payload)
        _wait_for(lambda: self.states()[0][1] == "settled", description="the question to close")
        self.assertEqual(self.sqlite_one("SELECT status, decided_by FROM human_approvals"), ("cancelled", "hubbot"))


if __name__ == "__main__":
    unittest.main()
