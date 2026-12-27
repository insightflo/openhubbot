"""Files reach the person who asks HubBot for them, and only that person.

Replays a real case: a bot had attached six audio files in a bot-to-bot room, the
person asked HubBot to bring them, and HubBot could only name them.
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_hubbot_room_routing_239 as routing  # noqa: E402
from test_broker_attachments import multipart  # noqa: E402

ROOM = "direct:hubbot"
SHARE = "/api/hubbot/internal/share-files"


class HubBotFilesTests(unittest.TestCase):
    # The live-broker harness, without that file's own tests.
    _harness = routing.HubBotRoomRouting239Tests
    _req = _harness._req
    _sql = _harness._sql
    _stop = _harness._stop
    _create_human = _harness._create_human
    _create_bot = _harness._create_bot
    _poll_until = _harness._poll_until
    tearDown = _harness.tearDown

    def setUp(self) -> None:
        self._harness.setUp(self)
        self.human = self._create_human("Asker")
        self.maker = self._create_bot("Maker", pid=7201)
        self.other = self._create_bot("Other", pid=7202)

    def _restart(self) -> None:
        self._stop()
        self.proc = subprocess.Popen(self.proc.args, cwd=routing.REPO_ROOT, env=self.env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertTrue(self._poll_until(self._is_up), "the hub did not come back")

    def _is_up(self) -> bool:
        try:
            return self._req("GET", "/health")[0] == 200
        except OSError:
            return False

    def _upload(self, name: str, content: bytes = b"ID3 audio", mime: str | None = None) -> str:
        body, content_type = multipart(("file", name, mime, content))
        request = urllib.request.Request(
            f"{self.base}/attachments", data=body, method="POST",
            headers={"Authorization": f"Bearer {routing.TOKEN}", "Content-Type": content_type},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())["id"]

    def _send(self, from_id: str, to_id: str, text: str, files: list[str], **extra) -> int:
        body = {"from_id": from_id, "to_id": to_id, "text": text, "attachments": files, **extra}
        status, payload = self._req("POST", "/api/messages", body)
        self.assertEqual(status, 201, payload)
        return int(payload["id"])

    def _samples(self, *numbers: int, to: str | None = None) -> int:
        files = [self._upload(f"sample_{n}.mp3", mime="application/octet-stream") for n in numbers]
        return self._send(self.maker, to or self.other, "샘플입니다", files)

    def _share(self, ids, expected: int = 201, **extra) -> dict:
        body = {"message_ids": ids, "room_id": ROOM, "requester_id": self.human, **extra}
        status, payload = self._req("POST", SHARE, body)
        self.assertEqual(status, expected, payload)
        return payload

    def _files_in(self, room: str) -> list[list[dict]]:
        status, page = self._req("GET", f"/api/rooms/{room}/messages?limit=40")
        self.assertEqual(status, 200, page)
        newest = sorted(page["messages"], key=lambda message: message["id"])
        return [message["attachments"] for message in newest if message["attachments"]]

    def _turns(self) -> list[dict]:
        with self.stub.lock:
            return [body for path, body in self.stub.posts if path == "/internal/turn"]

    # --- files a bot made ---

    def test_six_samples_from_a_bot_room_play_where_the_person_asked(self) -> None:
        first, second = self._samples(1, 2, 3), self._samples(4, 5, 6)
        shared = self._share([first, second], caption="음성 비교 샘플")
        self.assertEqual(shared["count"], 6)
        posted = self._files_in(ROOM)
        self.assertEqual([len(files) for files in posted], [5, 1], "five files fit one message")
        names = [file["name"] for files in posted for file in files]
        self.assertEqual(names, [f"sample_{n}.mp3" for n in range(1, 7)])
        self.assertEqual({file["mime"] for files in posted for file in files}, {"audio/mpeg"})
        texts = [row[0] for row in self._sql(
            "SELECT text FROM messages WHERE from_id = 'hubbot' AND room_id = ? ORDER BY id", (ROOM,))]
        self.assertEqual(texts, ["📎 음성 비교 샘플 (1/2)", "📎 음성 비교 샘플 (2/2)"])

        request = urllib.request.Request(
            f"{self.base}/attachments/{posted[0][0]['id']}?inline=1",
            headers={"Authorization": f"Bearer {routing.TOKEN}", "Range": "bytes=0-3"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            self.assertEqual(response.status, 206)
            self.assertEqual(response.headers["Content-Type"], "audio/mpeg")
            self.assertTrue(response.headers["Content-Disposition"].startswith("inline"))

    def test_search_names_the_files_of_a_hit(self) -> None:
        self._samples(1, 2)
        self._send(self.maker, self.other, "샘플입니다만 파일은 없습니다", [])
        status, found = self._req("GET", "/api/hubbot/rooms/search?q=%EC%83%98%ED%94%8C%EC%9E%85%EB%8B%88%EB%8B%A4")
        self.assertEqual(status, 200, found)
        self.assertEqual([hit.get("files") for hit in found["hits"]].count(["sample_1.mp3", "sample_2.mp3"]), 1, found)
        self.assertTrue(any("files" not in hit for hit in found["hits"]), found)

    def test_one_named_file_is_enough_and_a_wrong_name_lists_the_right_ones(self) -> None:
        source = self._samples(1, 2)
        self.assertEqual(self._share([source], file_names=["SAMPLE_2.mp3"])["count"], 1)
        refused = self._share([source], 404, file_names=["sample_9.mp3"])
        self.assertEqual(refused["error"], "no_files")
        self.assertIn("sample_1.mp3, sample_2.mp3", refused["message"])

    def test_a_cleaned_up_file_is_said_to_be_gone(self) -> None:
        source = self._samples(1)
        self._sql("DELETE FROM attachments")
        self.assertEqual(self._share([source], 410)["error"], "expired")
        self.assertEqual(self._files_in(ROOM), [])

    def test_no_bot_and_no_other_person_can_have_a_file_moved(self) -> None:
        second = self._create_human("Second")
        private = self._send(second, self.maker, "제 급여표", [self._upload("pay.csv", b"a,b", "text/csv")])
        back = self._send(self.maker, second, "정리했습니다", [self._upload("pay2.csv", b"a,b", "text/csv")])
        for source in (private, back):
            self.assertEqual(self._share([source], 403)["error"], "not_allowed")
        open_file = self._samples(1)
        for requester in (self.maker, "hubbot", "", "nobody"):
            self.assertEqual(self._share([open_file], 403, requester_id=requester)["error"], "not_allowed")
        # Rooms that do not exist are never made up.
        self.assertEqual(self._share([open_file], 400, room_id="direct:" + self.other)["error"], "invalid_request")
        self.assertEqual(self._share([open_file], 400, room_id="grp:none")["error"], "invalid_request")
        self.assertEqual(self._files_in(ROOM), [])

    def test_a_shared_room_only_gets_what_was_sent_for_it(self) -> None:
        status, room = self._req("POST", "/api/rooms", {"name": "팀 방", "members": [self.maker, self.human]})
        self.assertEqual(status, 201, room)
        group = room.get("id") or room["room"]["id"]
        self.assertEqual(self._share([self._samples(1)], 403, room_id=group)["error"], "not_allowed")

    def test_a_bot_cannot_name_the_room_its_file_is_for(self) -> None:
        status, room = self._req("POST", "/api/rooms", {"name": "팀 방", "members": [self.maker, self.human]})
        self.assertEqual(status, 201, room)
        group = room.get("id") or room["room"]["id"]
        claimed = self._send(self.maker, "hubbot", "이 방에 올려 주세요", [self._upload("bait.pdf")], room_id=group)
        self.assertEqual(self._sql("SELECT source_room_id FROM messages WHERE id = ?", (claimed,)), [(group,)])
        report = {"message_ids": [claimed], "room_id": group, "report": True}
        self.assertEqual(self._share([claimed], 403, room_id=group)["error"], "not_allowed")
        self.assertEqual(self._req("POST", SHARE, report)[0], 403)
        self.assertEqual(self._req("POST", SHARE, {**report, "room_id": ROOM})[0], 403)

        self._send("hubbot", self.maker, "표를 보내 주세요", [], source_room_id=group)
        elsewhere = self._send("hubbot", self.maker, "다른 일입니다", [], source_room_id=ROOM)
        # Quoting one question answers that one only, and without a quote it is the newest.
        for quote in ({"reply_to_id": elsewhere}, {}):
            other = self._send(self.maker, "hubbot", f"다른 답 {len(quote)}", [self._upload("other.pdf")], **quote)
            self.assertEqual(self._req("POST", SHARE, {**report, "message_ids": [other]})[0], 403)
            self.assertEqual(self._share([other], 403, room_id=group)["error"], "not_allowed")

        self._send("hubbot", self.maker, "표를 다시 보내 주세요", [], source_room_id=group)
        asked = self._send(self.maker, "hubbot", "여기 있습니다", [self._upload("table.pdf")])
        status, shared = self._req("POST", SHARE, {**report, "message_ids": [asked]})
        self.assertEqual((status, shared["count"]), (201, 1))

    def test_what_another_person_left_with_hubbot_stays_theirs(self) -> None:
        second = self._create_human("Second")
        theirs = self._send(second, "hubbot", "계약서", [self._upload("deal.pdf")])
        self.assertEqual(self._share([theirs], 403)["error"], "not_allowed")
        status, refused = self._req("POST", "/api/messages", {
            "from_id": "hubbot", "to_id": self.other, "text": "정리해 주세요", "source_room_id": ROOM,
            "file_message_id": theirs, "file_requester_id": self.human,
        })
        self.assertEqual((status, refused["error"]), (403, "not_allowed"))
        handed = self._share([theirs], requester_id=second)["messages"][0]["message_id"]
        self.assertEqual(self._share([handed], 403)["error"], "not_allowed")

    # --- files a bot sends back to HubBot ---

    def test_a_report_tells_the_engine_about_its_files_and_they_follow_once(self) -> None:
        self._send("hubbot", self.maker, "샘플을 보내 주세요", [], source_room_id=ROOM)
        report = self._samples(1, 2, 3, to="hubbot")
        self.assertTrue(self._poll_until(lambda: self.stub.bot_reports()))
        payload = self.stub.bot_reports()[0]
        self.assertEqual(payload["origin_room_id"], ROOM)
        self.assertEqual([file["name"] for file in payload["attachments"]], ["sample_1.mp3", "sample_2.mp3", "sample_3.mp3"])
        self.assertNotIn("id", payload["attachments"][0])

        body = {"message_ids": [report], "room_id": ROOM, "report": True}
        status, shared = self._req("POST", SHARE, body)
        self.assertEqual((status, shared["count"]), (201, 3))
        status, again = self._req("POST", SHARE, body)
        self.assertEqual((status, again["count"], again["messages"]), (201, 0, []))
        self.assertEqual([len(files) for files in self._files_in(ROOM)], [3])
        to_id = self._sql("SELECT to_id FROM messages WHERE id = ?", (shared["messages"][0]["message_id"],))
        self.assertEqual(to_id, [(self.human,)])

        # Not a report to HubBot: this path has no person behind it.
        status, refused = self._req("POST", SHARE, {**body, "message_ids": [self._samples(4)]})
        self.assertEqual((status, refused["error"]), (403, "not_allowed"))

    def test_a_question_is_still_the_persons_after_the_hub_restarts(self) -> None:
        asked = self._send("hubbot", self.maker, "샘플을 보내 주세요", [], source_room_id=ROOM)
        report = self._send(self.maker, "hubbot", "여기 있습니다", [self._upload("a.mp3")], reply_to_id=asked)
        # Earlier starts already relabelled this one; a schedule wake is a system note for good.
        before = self._send("hubbot", self.other, "표를 보내 주세요", [], source_room_id=ROOM)
        wake = self._send("hubbot", self.other, "일정 시간입니다", [])
        self._sql("UPDATE messages SET from_kind = 'system' WHERE id IN (?, ?)", (before, wake))
        self._restart()
        kinds = dict(self._sql("SELECT id, from_kind FROM messages WHERE from_id = 'hubbot'"))
        self.assertEqual(kinds, {asked: "peer", before: "peer", wake: "system"})

        late = self._send(self.other, "hubbot", "표입니다", [self._upload("late.pdf")], reply_to_id=before)
        status, shared = self._req("POST", SHARE, {"message_ids": [report, late], "room_id": ROOM, "report": True})
        self.assertEqual((status, shared.get("count")), (201, 2), shared)

    def test_a_report_the_engine_cannot_take_keeps_its_files(self) -> None:
        self._send("hubbot", self.maker, "표를 보내 주세요", [], source_room_id=ROOM)
        self._send(self.maker, "hubbot", "FALLBACK 표입니다", [self._upload("table.csv", b"a,b", "text/csv")])
        self.assertTrue(self._poll_until(lambda: self._files_in(ROOM)))
        self.assertEqual(self._files_in(ROOM)[0][0]["name"], "table.csv")

    # --- files a person attaches for HubBot ---

    def test_a_file_without_words_reaches_hubbot(self) -> None:
        source = self._send(self.human, "hubbot", "", [self._upload("shot.png", b"\x89PNG", "image/png")])
        self.assertTrue(self._poll_until(lambda: self._turns()))
        text = self._turns()[0]["text"]
        self.assertIn("글 없이 파일만", text)
        self.assertIn(f"[첨부 파일 1개 · 메시지 #{source}] \"shot.png\" (image/png, 4 B)", text)
        self.assertEqual(self._sql("SELECT text FROM messages WHERE id = ?", (source,)), [("",)])
        status, refused = self._req("POST", "/api/messages", {"from_id": self.human, "to_id": "hubbot", "text": " "})
        self.assertEqual(status, 400, refused)

    def test_hubbot_reads_a_short_text_file_and_still_knows_of_it_later(self) -> None:
        self._send(self.human, "hubbot", "이거 요약해 줘", [self._upload("memo.txt", "회의는 3시".encode(), "text/plain")])
        self.assertTrue(self._poll_until(lambda: self._turns()))
        self.assertIn("회의는 3시", self._turns()[0]["text"])
        self._send(self.human, "hubbot", "고마워", [])
        self.assertTrue(self._poll_until(lambda: len(self._turns()) == 2))
        history = [row["content"] for row in self._turns()[1]["history"]]
        self.assertTrue(any("이거 요약해 줘" in row and "memo.txt" in row for row in history), history)

    def test_hubbot_passes_on_only_what_the_person_has_in_that_room(self) -> None:
        own = self._send(self.human, "hubbot", "표", [self._upload("own.csv", b"a,b", "text/csv")])
        elsewhere = self._samples(1)

        def forward(source: int, requester: str) -> tuple[int, dict]:
            return self._req("POST", "/api/messages", {
                "from_id": "hubbot", "to_id": self.other, "text": "첨부한 표를 정리해 주세요",
                "source_room_id": ROOM, "file_message_id": source, "file_requester_id": requester,
            })

        status, sent = forward(own, self.human)
        self.assertEqual(status, 201, sent)
        self.assertEqual(self._files_in(f"direct:{self.other}")[0][0]["name"], "own.csv")
        for source, requester in ((elsewhere, self.human), (own, self.maker), (own, "")):
            status, refused = forward(source, requester)
            self.assertEqual((status, refused["error"]), (403, "not_allowed"))
        # Nobody but HubBot has this way of naming a file.
        status, plain = self._req("POST", "/api/messages", {
            "from_id": self.maker, "to_id": self.other, "text": "안녕", "file_message_id": own,
            "file_requester_id": self.human,
        })
        self.assertEqual(status, 201, plain)
        self.assertEqual(self._sql("SELECT attachments FROM messages WHERE id = ?", (plain["id"],))[0][0] or "[]", "[]")


if __name__ == "__main__":
    unittest.main()
