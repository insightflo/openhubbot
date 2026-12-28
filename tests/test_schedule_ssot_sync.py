"""Integration coverage for shared-state / unified Schedule synchronization."""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.parse
from unittest import mock

from tests.test_bot_schedules import BotScheduleTestCase, SSEClient, TOKEN


class ScheduleSsotSyncTests(BotScheduleTestCase):
    def test_explicit_schedule_status_mapping_and_noop_revision(self):
        bot = self.create_peer("sync-bot")
        for status, expected in (("done", "done"), ("blocked", "hold"), ("dropped", "done")):
            row = self.create_schedule(bot, title=f"{status} topic", theme=f"{status} topic")
            code, result = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": f"{status} topic", "summary": "update", "status": status, "schedule_id": row["id"]})
            self.assertEqual(code, 201, result)
            self.assertEqual(result["state"]["schedule_id"], row["id"])
            self.assertEqual(result["synced_schedule"]["status"], expected)
            if status == "dropped": self.assertIn("[중단/종료]", result["synced_schedule"]["details"])
        row = self.create_schedule(bot, title="same topic", theme="same topic")
        first = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "same topic", "summary": "identical", "status": "in_progress", "schedule_id": row["id"]})[1]["synced_schedule"]
        rev = first["revision"]
        again = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "same topic", "summary": "identical", "status": "in_progress", "schedule_id": row["id"]})[1]
        self.assertEqual(again["synced_schedule"]["revision"], rev)
        held = self.create_schedule(bot, title="resume", theme="resume", status="hold")
        resumed = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "resume", "summary": "resume", "status": "in_progress", "schedule_id": held["id"]})[1]
        self.assertEqual(resumed["synced_schedule"]["status"], "pending")

    def test_scheduled_at_create_link_dedup_and_delta(self):
        bot = self.create_peer("scheduled-bot")
        stream = SSEClient(f"{self.base}/api/stream?mode=delta", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        # Drain initial snapshot.
        stream.next_event(timeout=3)
        body = {"bot_id": bot, "topic": "planned", "summary": "work", "next_action": "ship", "scheduled_at": "2027-02-01T10:00:00Z", "duration_min": 90, "theme": "Roadmap"}
        first = self.request("POST", "/api/shared-states", body)[1]
        self.assertEqual(first["state"]["schedule_id"], first["synced_schedule"]["id"])
        self.assertEqual(first["synced_schedule"]["source"], "shared_state")
        self.assertEqual(first["synced_schedule"]["why"], "ship")
        self.assertEqual(first["synced_schedule"]["duration_min"], 90)
        self.assertRegex(first["synced_schedule"]["details"].splitlines()[-1], r"^\[공용원장 \d{2}/\d{2} \d{2}:\d{2} KST · in_progress\] work / 다음: ship$")
        retry = self.request("POST", "/api/shared-states", body)[1]["synced_schedule"]
        self.assertEqual(retry["revision"], first["synced_schedule"]["revision"])
        body["summary"] = "updated"
        body["scheduled_at"] = "2027-02-01T15:00:00Z"  # within the inclusive ±6h natural-key window
        second = self.request("POST", "/api/shared-states", body)[1]
        self.assertEqual(first["synced_schedule"]["id"], second["synced_schedule"]["id"])
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], 1)
        events = []
        import queue
        deadline = __import__("time").time() + 4
        while __import__("time").time() < deadline:
            try:
                ev, data = stream.next_event(timeout=.3)
                if ev == "schedule": events.append(data)
            except queue.Empty: pass
        self.assertTrue(any(e.get("created") is True and e.get("schedule", {}).get("id") == first["state"]["schedule_id"] for e in events))

    def test_topic_auto_match_unambiguous_ambiguous_and_hub(self):
        bot = self.create_peer("topic-bot")
        only = self.create_schedule(bot, title="one topic", theme="one topic")
        result = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "one topic", "summary": "yes"})[1]
        self.assertEqual(result["state"]["schedule_id"], only["id"])
        self.create_schedule(bot, title="ambiguous", theme="x")
        self.create_schedule(bot, title="y", theme="ambiguous")
        ambiguous = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "ambiguous", "summary": "no"})[1]
        self.assertIsNone(ambiguous["state"]["schedule_id"])
        hub = self.request("POST", "/api/shared-states", {"bot_id": "hub", "topic": "one topic", "summary": "no match"})[1]
        self.assertIsNone(hub["state"]["schedule_id"])

    def test_status_only_transition_appends_note_bumps_revision_and_emits_delta(self):
        bot = self.create_peer("transition-bot")
        row = self.create_schedule(bot, title="transition", theme="transition")
        stream = SSEClient(f"{self.base}/api/stream?mode=delta", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        stream.next_event(timeout=3)
        common = {"bot_id": bot, "topic": "transition", "summary": "same summary", "schedule_id": row["id"]}
        first = self.request("POST", "/api/shared-states", {**common, "status": "in_progress"})[1]["synced_schedule"]
        revision = first["revision"]
        changed = self.request("POST", "/api/shared-states", {**common, "status": "decided"})[1]["synced_schedule"]
        self.assertGreater(changed["revision"], revision)
        self.assertEqual(len([line for line in changed["details"].splitlines() if "[공용원장" in line]), 2)
        import queue
        deadline = __import__("time").time() + 4
        deltas = []
        while __import__("time").time() < deadline:
            try:
                event, data = stream.next_event(timeout=.3)
                if event == "schedule": deltas.append(data)
            except queue.Empty: pass
        self.assertTrue(any(item.get("schedule", {}).get("id") == row["id"] and item.get("schedule", {}).get("revision") == changed["revision"] for item in deltas))

    def test_plain_details_do_not_suppress_first_shared_state_note(self):
        bot = self.create_peer("plain-details-bot")
        row = self.create_schedule(bot, title="plain", theme="plain", details="same summary")
        changed = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "plain", "summary": "same summary", "status": "in_progress", "schedule_id": row["id"]})[1]["synced_schedule"]
        self.assertGreater(changed["revision"], row["revision"])
        self.assertEqual(changed["details"].splitlines()[0], "same summary")
        self.assertRegex(changed["details"].splitlines()[-1], r"^\[공용원장 \d{2}/\d{2} \d{2}:\d{2} KST · in_progress\] same summary$")

    def test_missing_explicit_schedule_id_does_not_fall_through_to_scheduled_at(self):
        bot = self.create_peer("missing-explicit-bot")
        before = self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0]
        result = self.request("POST", "/api/shared-states", {"bot_id": bot, "topic": "missing explicit", "summary": "do not create", "schedule_id": 987654321, "scheduled_at": "2027-02-01T10:00:00Z"})[1]
        self.assertIsNone(result["state"]["schedule_id"])
        self.assertNotIn("synced_schedule", result)
        self.assertEqual(self.sqlite_all("SELECT COUNT(*) FROM bot_schedules")[0][0], before)

    def test_direct_schedule_routes_including_delete(self):
        bot = self.create_peer("direct-schedule")
        body = self.schedule_body(bot)
        self.assertEqual(self.request("GET", "/schedules", token=None)[0], 401)
        code, created = self.request("POST", "/schedules", body)
        self.assertEqual(code, 201, created)
        sid = created["schedule"]["id"]
        self.assertEqual(self.request("GET", "/schedules")[0], 200)
        self.assertEqual(self.request("GET", f"/schedules/{sid}")[0], 200)
        self.assertEqual(self.request("PATCH", f"/schedules/{sid}", {"title": "patched"})[0], 200)
        self.assertEqual(self.request("DELETE", f"/schedules/{sid}")[0], 200)
        self.assertEqual(self.request("DELETE", f"/schedules/{sid}")[0], 404)

    def test_mcp_tools_guide_and_client(self):
        bot = self.create_peer("mcp-scheduler")
        state_rpc = self.request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "record_shared_state", "arguments": {"bot_id": bot, "topic": "mcp plan", "summary": "scheduled", "scheduled_at": "2027-03-01T10:00:00Z"}}})[1]
        self.assertEqual(state_rpc["result"]["isError"], False)
        schedule_rpc = self.request("POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_schedules", "arguments": {"bot_id": bot, "status": "pending", "limit": 20}}})[1]
        self.assertEqual(schedule_rpc["result"]["isError"], False)
        self.assertIn("mcp plan", schedule_rpc["result"]["content"][0]["text"])
        source = (__import__("pathlib").Path(__file__).resolve().parents[1] / "broker.remote-hub.ts").read_text()
        self.assertIn('name: "list_schedules"', source)
        self.assertIn("unified Schedule", self.request("GET", "/guide")[1]["summary"])
        guide = self.request("GET", "/guide?format=md")[1].get("raw", "")
        if not guide:
            import urllib.request
            with urllib.request.urlopen(self.base + "/guide?format=md") as r: guide = r.read().decode()
        self.assertIn("/schedules", guide)
        import peers_client
        args = peers_client.build_parser().parse_args(["schedules"])
        self.assertEqual(args.cmd, "schedules")
        import io
        import urllib.request
        with mock.patch.object(peers_client.urllib.request, "urlopen", return_value=io.BytesIO(b'{"schedules":[]}')) as opened, mock.patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(peers_client.main(["schedules"]), 0)
        sent_request = opened.call_args.args[0]
        self.assertEqual(sent_request.get_header("User-agent"), f"claude-peers-client/{peers_client.CLIENT_VERSION}")
        self.assertEqual(peers_client.build_parser().parse_args(["record-state", "--topic", "t", "--summary", "s", "--scheduled-at", "2027-01-01T00:00:00Z"]).scheduled_at, "2027-01-01T00:00:00Z")
        captures = []
        class FakeClient:
            peer_id = "peer-1"
            name = "peer"
            def __init__(self, **kwargs): pass
            def request_json(self, method, path, payload): captures.append(payload); return {"ok": True}
        with mock.patch.object(peers_client, "PeersClient", FakeClient), mock.patch("sys.stdout", new_callable=__import__("io").StringIO):
            peers_client.main(["--name", "peer", "record-state", "--topic", "t", "--summary", "s", "--scheduled-at", "2027-01-01T00:00:00Z", "--duration-min", "30", "--theme", "theme"])
            peers_client.main(["record-state", "--bot-id", "peer-1", "--topic", "t", "--summary", "s", "--scheduled-at", "2027-01-01T00:00:00Z", "--duration-min", "30", "--theme", "theme"])
        for payload in captures:
            self.assertEqual((payload["scheduled_at"], payload["duration_min"], payload["theme"]), ("2027-01-01T00:00:00Z", 30, "theme"))
        py = (self.__class__.__module__ and __import__("pathlib").Path(__file__).resolve().parents[1] / "peers_client.py").read_text()
        self.assertIn('"duration_min", "scheduled_at", "theme"', py)

