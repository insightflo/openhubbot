from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from tests.test_alerts_stream import SSEClient
from tests.test_broker_aliases import BROKER_PATH, REPO_ROOT, TOKEN, _create_legacy_db, _free_port


class NotifyPolicyUnitTests(unittest.TestCase):
    """Pure unit checks on broker/notify_policy.ts via bun."""

    def _run_bun(self, script: str) -> dict:
        proc = subprocess.run(
            ["bun", "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, f"bun failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        return json.loads(proc.stdout.strip())

    def test_four_tier_matrix_and_incident_parser(self) -> None:
        script = r"""
import {
  canDispatchNotify,
  getOutageOfflineThresholdMs,
  parseIncidentMarker,
  resolveEffectiveNotifyMode,
  shouldOpenOfflineIncident,
} from "./broker/notify_policy.ts";

const modes = ["all", "focus", "decisions", "off"];
const matrix = {};
for (const m of modes) {
  matrix[m] = {
    approval: canDispatchNotify(m, "approval"),
    incident_open: canDispatchNotify(m, "incident_open"),
    incident_resolve: canDispatchNotify(m, "incident_resolve"),
    daily_briefing: canDispatchNotify(m, "daily_briefing"),
    task_review: canDispatchNotify(m, "task_review"),
    schedule_escalation: canDispatchNotify(m, "schedule_escalation"),
    proactive: canDispatchNotify(m, "proactive"),
    direct_reply: canDispatchNotify(m, "message", { replyToHuman: true }),
    first_window_reply: canDispatchNotify(m, "message", { firstBotReplyInHumanWindow: true }),
    second_window_msg: canDispatchNotify(m, "message", {}),
    system_msg: canDispatchNotify(m, "message", { firstBotReplyInHumanWindow: true, fromKind: "system" }),
  };
}

const parser = {
  open: parseIncidentMarker("[장애] API-Gateway\n상세 내용"),
  open_leading_blank: parseIncidentMarker("\n\n[장애] payments db"),
  open_double_tag: parseIncidentMarker("[장애] [장애] x"),
  resolve: parseIncidentMarker("[장애해소] api-gateway"),
  reject_code_fence: parseIncidentMarker("```\n[장애] api-gateway\n```"),
  reject_tilde_fence: parseIncidentMarker("~~~\n[장애] api-gateway\n~~~"),
  reject_quote: parseIncidentMarker("> [장애] api-gateway"),
  reject_inline_backtick: parseIncidentMarker("`[장애] api-gateway`"),
  reject_prose: parseIncidentMarker("참고: [장애] api-gateway 는 예시입니다"),
  reject_empty_target: parseIncidentMarker("[장애]   "),
  reject_punct_only: parseIncidentMarker("[장애] ---"),
};

const flap = {
  default_threshold: getOutageOfflineThresholdMs(undefined),
  before_15m: shouldOpenOfflineIncident(1000, 1000 + (15 * 60_000 - 1000)),
  after_15m: shouldOpenOfflineIncident(1000, 1000 + (15 * 60_000 + 1000)),
  short: shouldOpenOfflineIncident(1000, 1000 + 60_000, 300_000),
  exact: shouldOpenOfflineIncident(1000, 1000 + 300_000, 300_000),
  none: shouldOpenOfflineIncident(null, 500_000, 300_000),
};

const resolved = {
  explicit: resolveEffectiveNotifyMode({ notifyMode: "decisions", notifyMuted: true, defaultMode: "all" }),
  legacy_muted: resolveEffectiveNotifyMode({ notifyMode: null, notifyMuted: true, defaultMode: "all" }),
  default_inherit: resolveEffectiveNotifyMode({ notifyMode: null, notifyMuted: false, defaultMode: "focus" }),
};

console.log(JSON.stringify({ matrix, parser, flap, resolved }));
"""
        data = self._run_bun(script)
        m = data["matrix"]

        # all allows everything
        self.assertTrue(all(m["all"].values()))
        # off blocks everything including approvals and incidents
        self.assertFalse(any(m["off"].values()))

        # decisions allows approvals, incidents, briefings only
        for k in ("approval", "incident_open", "incident_resolve", "daily_briefing"):
            self.assertTrue(m["decisions"][k], f"decisions should allow {k}")
        for k in ("task_review", "schedule_escalation", "proactive", "direct_reply", "first_window_reply", "second_window_msg", "system_msg"):
            self.assertFalse(m["decisions"][k], f"decisions should block {k}")

        # focus adds direct replies + first window reply (non-system, non-proactive)
        for k in ("approval", "incident_open", "incident_resolve", "daily_briefing", "task_review", "schedule_escalation", "direct_reply", "first_window_reply"):
            self.assertTrue(m["focus"][k], f"focus should allow {k}")
        for k in ("proactive", "second_window_msg", "system_msg"):
            self.assertFalse(m["focus"][k], f"focus should block {k}")

        # parser checks
        self.assertEqual(data["parser"]["open"]["kind"], "open")
        self.assertEqual(data["parser"]["open"]["targetKey"], "api-gateway")
        self.assertEqual(data["parser"]["open_leading_blank"]["targetKey"], "payments db")
        self.assertEqual(data["parser"]["open_double_tag"]["targetKey"], "x")
        self.assertEqual(data["parser"]["resolve"]["kind"], "resolve")
        self.assertEqual(data["parser"]["resolve"]["targetKey"], "api-gateway")
        for rej in (
            "reject_code_fence",
            "reject_tilde_fence",
            "reject_quote",
            "reject_inline_backtick",
            "reject_prose",
            "reject_empty_target",
            "reject_punct_only",
        ):
            self.assertIsNone(data["parser"][rej], f"{rej} should be rejected")

        # flap guard (default 15 minutes per Duet requirement)
        self.assertEqual(data["flap"]["default_threshold"], 15 * 60_000)
        self.assertFalse(data["flap"]["before_15m"])
        self.assertTrue(data["flap"]["after_15m"])
        self.assertFalse(data["flap"]["short"])
        self.assertTrue(data["flap"]["exact"])
        self.assertFalse(data["flap"]["none"])

        # effective mode resolution
        self.assertEqual(data["resolved"]["explicit"], "decisions")
        self.assertEqual(data["resolved"]["legacy_muted"], "off")
        self.assertEqual(data["resolved"]["default_inherit"], "focus")


class NotifyModeBrokerCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "peers.db"
        _create_legacy_db(self.db_path)
        self.streams: list[SSEClient] = []
        self.process: subprocess.Popen[bytes] | None = None
        self.start_broker()

    extra_env: dict[str, str] = {}

    def start_broker(self) -> None:
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        env = dict(
            os.environ,
            CLAUDE_PEERS_PORT=str(self.port),
            CLAUDE_PEERS_DB=str(self.db_path),
            CLAUDE_PEERS_HUB_TOKEN=TOKEN,
            CLAUDE_PEERS_STALE_TIMEOUT_MS="60000",
            **self.extra_env,
        )
        self.process = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.fail(f"broker exited: {self.process.communicate()!r}")
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=0.2):
                    return
            except OSError:
                time.sleep(0.02)
        self.fail("broker did not become healthy")

    def stop_broker(self) -> None:
        if self.process:
            if self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=2)
            try:
                self.process.communicate(timeout=1)
            except Exception:
                pass
            self.process = None

    def tearDown(self) -> None:
        for stream in self.streams:
            stream.close()
        self.stop_broker()
        self.tempdir.cleanup()

    def req(self, method: str, path: str, body: dict | None = None, status: int = 200) -> dict:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            self.assertEqual(exc.code, status, f"{method} {path}: {raw}")
            return json.loads(raw) if raw else {}
        raw = response.read().decode()
        self.assertEqual(response.status, status, f"{method} {path}: {raw}")
        return json.loads(raw) if raw else {}

    def open_alerts(self) -> SSEClient:
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        ev, payload, _ = stream.next_event()
        self.assertEqual(ev, "alert_init")
        for peer in payload["peers"]:
            self.assertEqual(set(peer.keys()), {"id", "role", "notify_muted"})
        return stream

    def stored_setting(self, key: str) -> str | None:
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute("SELECT value FROM hub_settings WHERE key = ?", (key,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def _create_bot(self, alias: str) -> str:
        res = self.req("POST", "/api/peers", {"alias": alias, "role": "peer"}, status=201)
        return res["id"]

    def _create_human(self, alias: str = "CEO") -> str:
        res = self.req("POST", "/api/peers", {"alias": alias, "role": "human"}, status=201)
        return res["id"]


class NotifyModeIntegrationTests(NotifyModeBrokerCase):
    def test_hubbot_notify_mode_no_premature_row_and_default_setting(self) -> None:
        self.assertIsNone(self.stored_setting("hubbot_notify_muted"))
        self.assertIsNone(self.stored_setting("hubbot_notify_mode"))
        self.assertIsNone(self.stored_setting("default_notify_mode"))

        settings = self.req("GET", "/api/settings")
        self.assertEqual(settings["default_notify_mode"], "all")

        hb = self.req("GET", "/api/hubbot/notify-mode")
        self.assertEqual(hb["notify_mode"], "all")
        self.assertIs(hb["notify_muted"], False)
        self.assertIsNone(self.stored_setting("hubbot_notify_muted"))
        self.assertIsNone(self.stored_setting("hubbot_notify_mode"))

        # Setting default_notify_mode propagates to unset peers & unset hubbot
        bot_id = self._create_bot("DefaultInheritBot")
        patched_settings = self.req("PATCH", "/api/settings", {"default_notify_mode": "decisions"})
        self.assertEqual(patched_settings["default_notify_mode"], "decisions")
        self.req("PATCH", "/api/settings", {"default_notify_mode": "bogus"}, status=400)

        peers_payload = self.req("GET", "/api/peers")
        bot = next(p for p in peers_payload["peers"] if p["id"] == bot_id)
        self.assertEqual(bot["notify_mode"], "decisions")
        self.assertIs(bot["notify_muted"], False)
        self.assertEqual(peers_payload["hubbot_peer"]["notify_mode"], "decisions")
        self.assertIs(peers_payload["hubbot_peer"]["notify_muted"], False)

        # Explicit PATCH /api/hubbot/notify-mode writes both keys and keeps 3-key alert contract
        patched_hb = self.req("PATCH", "/api/hubbot/notify-mode", {"notify_mode": "off"})
        self.assertEqual(patched_hb["notify_mode"], "off")
        self.assertIs(patched_hb["notify_muted"], True)
        self.assertEqual(self.stored_setting("hubbot_notify_mode"), "off")
        self.assertEqual(self.stored_setting("hubbot_notify_muted"), "1")

    def test_legacy_patch_and_precedence(self) -> None:
        bot_id = self._create_bot("LegacyBot")
        res = self.req("PATCH", f"/api/peers/{bot_id}", {"notify_muted": True})
        self.assertEqual(res["notify_mode"], "off")
        self.assertIs(res["notify_muted"], True)

        res = self.req("PATCH", f"/api/peers/{bot_id}", {"notify_muted": False})
        self.assertEqual(res["notify_mode"], "all")
        self.assertIs(res["notify_muted"], False)

        # When both are passed, notify_mode wins
        res = self.req("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "decisions", "notify_muted": True})
        self.assertEqual(res["notify_mode"], "decisions")
        self.assertIs(res["notify_muted"], False)

        # alert_peers keeps notify_muted == False for decisions
        stream = SSEClient(f"{self.base}/api/stream?mode=alerts", headers={"Authorization": f"Bearer {TOKEN}"})
        self.streams.append(stream)
        ev, payload, _ = stream.next_event()
        self.assertEqual(ev, "alert_init")
        entry = next(p for p in payload["peers"] if p["id"] == bot_id)
        self.assertEqual(set(entry.keys()), {"id", "role", "notify_muted"})
        self.assertIs(entry["notify_muted"], False)

        self.req("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "invalid"}, status=400)

    def test_decisions_mode_approvals_briefing_and_off_blocks_sse(self) -> None:
        human_id = self._create_human()
        bot_id = self._create_bot("DecisionsBot")
        self.req("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "decisions"})
        alerts = self.open_alerts()

        # Regular proactive message suppressed in decisions (/send-message is the alert path)
        self.req("POST", "/send-message", {
            "from_id": bot_id, "to_id": human_id, "text": "주기적 진행 보고입니다", "proactive": True,
        })
        alerts.assert_no_event(0.25)

        # P1 #2: Non-hubbot bot passing daily_briefing: true must NOT bypass decisions mode
        self.req("POST", "/send-message", {
            "from_id": bot_id, "to_id": human_id, "text": "가짜 일일 브리핑", "daily_briefing": True,
        })
        alerts.assert_no_event(0.25)

        # Trusted HUBBOT daily briefing passes in decisions
        brief = self.req("POST", "/api/messages", {
            "from_id": "hubbot", "to_id": human_id, "text": "오늘의 일일 브리핑", "daily_briefing": True,
        }, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["id"], brief["id"])

        # Approval card ALWAYS passes in decisions
        appr = self.req("POST", "/api/approvals", {
            "requester_id": bot_id, "target_human_id": human_id, "title": "배포 승인 요청", "summary": "v1.2",
        }, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertIn(f"[승인요청 #{appr['approval']['id']}]", payload["text"])

        # Seed a fake push subscription to verify `off` records zero approval WebPush claims
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "INSERT INTO push_subscriptions (endpoint, p256dh, auth, label, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("https://push.example/test", "p256", "auth", "test", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z"),
            )
            conn.commit()
        finally:
            conn.close()

        # With HubBot off too, nobody rings: no approval SSE and no WebPush claim.
        for peer in (bot_id, "hubbot"):
            self.req("PATCH", f"/api/peers/{peer}", {"notify_mode": "off"})
            ev_p, _, _ = alerts.next_event()
            self.assertEqual(ev_p, "alert_peers")

        blocked_appr = self.req("POST", "/api/approvals", {
            "requester_id": bot_id, "target_human_id": human_id, "title": "끔 상태 승인", "summary": "blocked",
        }, status=201)
        self.req("POST", "/api/messages", {
            "from_id": bot_id, "to_id": human_id, "text": "[장애] db-down",
        }, status=201)
        alerts.assert_no_event(0.3)
        conn = sqlite3.connect(self.db_path)
        try:
            claims = conn.execute(
                "SELECT COUNT(*) FROM escalation_dispatches WHERE object_key = ?",
                (f"approval:{blocked_appr['approval']['id']}",),
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(claims, 0, "off mode must suppress WebPush escalation claims")

    def test_focus_mode_direct_and_first_reply_window(self) -> None:
        human_id = self._create_human()
        bot_id = self._create_bot("FocusBot")
        self.req("PATCH", f"/api/peers/{bot_id}", {"notify_mode": "focus"})
        alerts = self.open_alerts()
        room = f"direct:{bot_id}"

        # Proactive message without prior human msg -> suppressed
        self.req("POST", "/send-message", {
            "from_id": bot_id, "to_id": human_id, "room_id": room, "text": "자발적 보고", "proactive": True,
        })
        alerts.assert_no_event(0.25)

        # Human speaks (use /api/messages so we get the message id for reply_to_id)
        h = self.req("POST", "/api/messages", {
            "from_id": human_id, "to_id": bot_id, "room_id": room, "text": "현재 상태 알려줘",
        }, status=201)

        # First bot reply in 15-min window (reply_to_id null) -> allowed!
        self.req("POST", "/send-message", {
            "from_id": bot_id, "to_id": human_id, "room_id": room, "text": "정상 가동 중입니다.",
        })
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["text"], "정상 가동 중입니다.")

        # Second bot message in same window (reply_to_id null) -> suppressed!
        self.req("POST", "/send-message", {
            "from_id": bot_id, "to_id": human_id, "room_id": room, "text": "추가 잡담입니다.",
        })
        alerts.assert_no_event(0.25)

        # Explicit reply_to_id pointing to human -> allowed!
        self.req("POST", "/send-message", {
            "from_id": bot_id, "to_id": human_id, "room_id": room, "reply_to_id": h["id"], "text": "명시적 답장입니다.",
        })
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["text"], "명시적 답장입니다.")

    def test_shared_room_focus_per_bot_slot_and_legacy_hubbot_mute_sticky(self) -> None:
        # Legacy hubbot_notify_muted=1 DB row stays 'off' even after default_notify_mode changes
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "INSERT INTO hub_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                ("hubbot_notify_muted", "1"),
            )
            conn.execute("DELETE FROM hub_settings WHERE key = 'hubbot_notify_mode'")
            conn.commit()
        finally:
            conn.close()
        self.req("PATCH", "/api/settings", {"default_notify_mode": "focus"})
        hb = self.req("GET", "/api/hubbot/notify-mode")
        self.assertEqual(hb["notify_mode"], "off")
        self.assertIs(hb["notify_muted"], True)

        # Shared group room: Bot A replying must NOT steal Bot B's first focus reply slot
        human_id = self._create_human()
        bot_a = self._create_bot("GroupBotA")
        bot_b = self._create_bot("GroupBotB")
        self.req("PATCH", f"/api/peers/{bot_a}", {"notify_mode": "focus"})
        self.req("PATCH", f"/api/peers/{bot_b}", {"notify_mode": "focus"})
        room = "grp:focus-shared"
        self.req("POST", "/api/rooms", {"id": room, "name": "FocusGroup", "members": [human_id, bot_a, bot_b]}, status=201)
        alerts = self.open_alerts()

        self.req("POST", "/send-message", {
            "from_id": human_id, "to_id": bot_a, "room_id": room, "text": "각자 상태 보고",
        })
        self.req("POST", "/send-message", {
            "from_id": bot_a, "to_id": human_id, "room_id": room, "text": "A 정상",
        })
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["from_id"], bot_a)
        self.assertEqual(payload["text"], "A 정상")

        self.req("POST", "/send-message", {
            "from_id": bot_b, "to_id": human_id, "room_id": room, "text": "B 정상",
        })
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["from_id"], bot_b)
        self.assertEqual(payload["text"], "B 정상")

        # Second message from Bot B in same window -> suppressed
        self.req("POST", "/send-message", {
            "from_id": bot_b, "to_id": human_id, "room_id": room, "text": "B 추가 메시지",
        })
        alerts.assert_no_event(0.25)

    def test_hubbot_internal_message_progress_stays_silent(self) -> None:
        human_id = self._create_human()
        alerts = self.open_alerts()
        # Internal progress line must NOT fire alert SSE
        self.req("POST", "/hubbot/internal/post", {
            "to_id": human_id, "text": "점검 진행 중...",
        })
        alerts.assert_no_event(0.25)
        # Explicit incident from internal HubBot DOES fire
        inc = self.req("POST", "/hubbot/internal/post", {
            "to_id": human_id, "text": "[장애] hubbot-monitor",
        })
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["id"], inc["message_id"])

    def test_incident_dedup_across_two_bots_and_reject_spoofed(self) -> None:
        human_id = self._create_human()
        bot_a = self._create_bot("WatchBotA")
        bot_b = self._create_bot("WatchBotB")
        self.req("PATCH", f"/api/peers/{bot_a}", {"notify_mode": "decisions"})
        self.req("PATCH", f"/api/peers/{bot_b}", {"notify_mode": "decisions"})
        alerts = self.open_alerts()

        # Quoted / code-fenced markers are ignored (no incident row, no decisions alert)
        self.req("POST", "/api/messages", {
            "from_id": bot_a, "to_id": human_id, "text": "> [장애] fake-db",
        }, status=201)
        self.req("POST", "/api/messages", {
            "from_id": bot_a, "to_id": human_id, "text": "```\n[장애] fake-db-2\n```",
        }, status=201)
        alerts.assert_no_event(0.25)
        self.assertEqual(self.req("GET", "/api/incidents")["incidents"], [])

        # Bot A opens incident -> 1 alert
        m1 = self.req("POST", "/api/messages", {
            "from_id": bot_a, "to_id": human_id, "text": "[장애] Payments-DB\n응답 지연",
        }, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertNotEqual(payload["id"], m1["id"])
        self.assertEqual((payload["from_id"], payload["room_id"]), ("hubbot", "direct:hubbot"))
        self.assertEqual(payload["text"], "[장애] Payments-DB\n보고한 봇: WatchBotA\n응답 지연")

        # Bot B repeats same normalized target -> NO second alert
        self.req("POST", "/api/messages", {
            "from_id": bot_b, "to_id": human_id, "text": "[장애] payments-db\n여전히 지연",
        }, status=201)
        alerts.assert_no_event(0.25)

        open_list = self.req("GET", "/api/incidents?state=open")["incidents"]
        self.assertEqual(len(open_list), 1)
        self.assertEqual(open_list[0]["target_key"], "payments-db")
        self.assertEqual(open_list[0]["opened_by"], bot_a)

        # Bot B resolves -> 1 resolve alert
        self.req("POST", "/api/messages", {
            "from_id": bot_b, "to_id": human_id, "text": "[장애해소] payments-db\n정상 복구",
        }, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertEqual(payload["from_id"], "hubbot")
        self.assertEqual(payload["text"], "[장애해소] payments-db\n보고한 봇: WatchBotB\n정상 복구")

        # Bot A repeats resolve -> NO duplicate alert
        self.req("POST", "/api/messages", {
            "from_id": bot_a, "to_id": human_id, "text": "[장애해소] Payments-DB",
        }, status=201)
        alerts.assert_no_event(0.25)
        self.assertEqual(self.req("GET", "/api/incidents?state=open")["incidents"], [])
        resolved_list = self.req("GET", "/api/incidents?state=resolved")["incidents"]
        self.assertEqual(len(resolved_list), 1)
        self.assertEqual(resolved_list[0]["resolved_by"], bot_b)

    def test_muted_bot_outage_rings_under_hubbot(self) -> None:
        human_id = self._create_human()
        muted = self._create_bot("MutedBot")
        self.req("PATCH", f"/api/peers/{muted}", {"notify_muted": True})
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "decisions"})
        alerts = self.open_alerts()
        for text in ("[장애] 결제\n응답 없음", "[장애해소] 결제\n정상"):
            self.req("POST", "/api/messages", {"from_id": muted, "to_id": human_id, "text": text}, status=201)
            ev, payload, _ = alerts.next_event()
            head, detail = text.split("\n")
            self.assertEqual((ev, payload["from_id"]), ("message", "hubbot"))
            self.assertEqual(payload["text"], f"{head}\n보고한 봇: MutedBot\n{detail}")
        # Everything else the muted bot says stays silent.
        self.req("POST", "/api/messages", {"from_id": muted, "to_id": human_id, "text": "작업을 마쳤습니다."}, status=201)
        alerts.assert_no_event(0.3)

    def test_muted_bot_cannot_swallow_incident(self) -> None:
        human_id = self._create_human()
        muted = self._create_bot("MutedBot")
        audible = self._create_bot("AudibleBot")
        self.req("PATCH", f"/api/peers/{muted}", {"notify_mode": "off"})
        self.req("PATCH", f"/api/peers/{audible}", {"notify_mode": "decisions"})
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "off"})
        alerts = self.open_alerts()
        self.req("POST", "/api/messages", {"from_id": muted, "to_id": human_id, "text": "[장애] 결제"}, status=201)
        alerts.assert_no_event(0.25)
        self.assertEqual(self.req("GET", "/api/incidents")["incidents"], [])
        self.req("POST", "/api/messages", {"from_id": audible, "to_id": human_id, "text": "[장애] 결제"}, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual((ev, payload["from_id"], payload["text"]), ("message", audible, "[장애] 결제"))

    def test_hubbot_off_leaves_the_reporting_bot_ringing(self) -> None:
        human_id = self._create_human()
        bot = self._create_bot("WatchBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "decisions"})
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "off"})
        alerts = self.open_alerts()
        m = self.req("POST", "/api/messages", {"from_id": bot, "to_id": human_id, "text": "[장애] 결제"}, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual((ev, payload["id"], payload["from_id"]), ("message", m["id"], bot))
        card = self.req("POST", "/api/approvals", {"requester_id": bot, "title": "배포"}, status=201)["approval"]
        ev, payload, _ = alerts.next_event()
        self.assertEqual((payload["id"], payload["from_id"]), (card["relay_message_id"], bot))

    def test_muted_bot_card_rings_under_hubbot(self) -> None:
        human_id = self._create_human()
        bot = self._create_bot("MutedBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "off"})
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "decisions"})
        # The human just wrote to the bot: its own card would not ring, so HubBot still asks.
        self.req("POST", "/api/messages", {"from_id": human_id, "to_id": bot, "text": "진행해 줘"}, status=201)
        alerts = self.open_alerts()
        card = self.req("POST", "/api/approvals", {"requester_id": bot, "title": "배포"}, status=201)["approval"]
        ev, payload, _ = alerts.next_event()
        self.assertEqual((ev, payload["id"], payload["from_id"], payload["room_id"]),
                         ("message", card["relay_message_id"], "hubbot", "direct:hubbot"))
        self.assertIn("요청한 봇: MutedBot", payload["text"])
        self.req("POST", "/send-message", {"from_id": bot, "to_id": human_id, "text": "[승인요청] 이전할까요?"})
        ev, payload, _ = alerts.next_event()
        self.assertEqual(payload["from_id"], "hubbot")
        alerts.assert_no_event(0.3)

    def test_card_is_silent_when_bot_and_hubbot_are_both_muted(self) -> None:
        self._create_human()
        bot = self._create_bot("MutedBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "off"})
        self.req("PATCH", "/api/peers/hubbot", {"notify_mode": "off"})
        alerts = self.open_alerts()
        self.req("POST", "/api/approvals", {"requester_id": bot, "title": "배포"}, status=201)
        alerts.assert_no_event(0.3)

    def test_unmute_returns_to_the_mode_before_muting(self) -> None:
        bot = self._create_bot("ToggleBot")
        for target in (bot, "hubbot"):
            self.req("PATCH", f"/api/peers/{target}", {"notify_mode": "decisions"})
            for muted, mode in ((False, "decisions"), (True, "off"), (True, "off"), (False, "decisions")):
                res = self.req("PATCH", f"/api/peers/{target}", {"notify_muted": muted})
                self.assertEqual(res["notify_mode"], mode)

    def test_marker_named_inside_a_sentence_is_not_a_request(self) -> None:
        human_id = self._create_human()
        bot_a, bot_b = self._create_bot("AskBot"), self._create_bot("PeerBot")
        for text in ("봇이 직접 쓴 [승인요청] 글도 카드가 됩니다.", "- 이제 [승인요청]은 줄 앞에만 씁니다."):
            self.req("POST", "/send-message", {"from_id": bot_a, "to_id": bot_b, "text": text})
            self.req("POST", "/send-message", {"from_id": bot_a, "to_id": human_id, "text": text})
        self.assertEqual(self.req("GET", "/api/approvals?status=pending")["approvals"], [])
        self.req("POST", "/send-message", {"from_id": bot_a, "to_id": human_id, "text": "🔔 [배포] [승인요청] 진행할까요?"})
        self.assertEqual(len(self.req("GET", "/api/approvals?status=pending")["approvals"]), 1)

    def test_incident_from_a_task_room_names_the_room(self) -> None:
        human_id = self._create_human()
        bot = self._create_bot("WatchBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "decisions"})
        alerts = self.open_alerts()
        self.req("POST", "/api/messages", {"from_id": bot, "to_id": human_id, "text": "[장애] 검색\n응답 없음",
                                           "room_id": "grp:ops"}, status=201)
        _, payload, _ = alerts.next_event()
        self.assertEqual(payload["room_id"], "direct:hubbot")
        self.assertEqual(payload["text"].split("\n")[1], "보고한 봇: WatchBot (방: grp:ops)")

    def test_explicit_request_text_rings_once_as_a_hubbot_card(self) -> None:
        human_id = self._create_human()
        bot = self._create_bot("AskBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "focus"})
        alerts = self.open_alerts()
        self.req("POST", "/send-message", {
            "from_id": bot, "to_id": human_id, "text": "[승인요청] 배포할까요?\n검수 완료",
        })
        ev, payload, _ = alerts.next_event()
        self.assertEqual((ev, payload["from_id"], payload["room_id"]), ("message", "hubbot", "direct:hubbot"))
        self.assertIn("요청한 봇: AskBot", payload["text"])
        alerts.assert_no_event(0.25)
        # The bot's own text already became a card, so it must not wait for the briefing too.
        self.assertEqual(self.req("GET", "/api/hubbot/internal/briefing-items")["items"], [])

    def test_decision_on_hubbot_card_does_not_open_the_bots_reply_window(self) -> None:
        human_id = self._create_human()
        bot = self._create_bot("AskBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "focus"})
        alerts = self.open_alerts()
        card = self.req("POST", "/api/approvals", {"requester_id": bot, "title": "배포"}, status=201)["approval"]
        self.assertEqual(alerts.next_event()[1]["from_id"], "hubbot")
        note_id = self.req("POST", f"/api/approvals/{card['id']}/decide", {
            "decision": "approved", "decided_by": human_id,
        })["message_id"]
        note = next(m for m in self.req("GET", "/api/messages?limit=50")["messages"] if m["id"] == note_id)
        self.assertEqual((note["to_id"], note["room_id"], note["reply_to_id"]), (bot, f"direct:{bot}", None))
        self.req("POST", "/send-message", {"from_id": bot, "to_id": human_id, "text": "네, 배포를 시작합니다.",
                                           "room_id": f"direct:{bot}"})
        self.req("POST", "/send-message", {"from_id": bot, "to_id": human_id, "text": "배포가 끝났습니다.",
                                           "room_id": f"direct:{bot}", "reply_to_id": note_id})
        alerts.assert_no_event(0.4)

        # Once the human writes to the bot, it answers and asks under its own name.
        self.req("POST", "/api/messages", {"from_id": human_id, "to_id": bot, "text": "잘 됐어?",
                                           "room_id": f"direct:{bot}"}, status=201)
        self.req("POST", "/send-message", {"from_id": bot, "to_id": human_id, "text": "네, 잘 됐습니다.",
                                           "room_id": f"direct:{bot}"})
        self.assertEqual(alerts.next_event()[1]["text"], "네, 잘 됐습니다.")
        self.req("POST", "/api/approvals", {"requester_id": bot, "title": "다음 단계"}, status=201)
        ev, payload, _ = alerts.next_event()
        self.assertEqual((payload["from_id"], payload["room_id"]), (bot, f"direct:{bot}"))

    def test_stale_open_incident_rings_again_and_unknown_resolve_rings_once(self) -> None:
        human_id = self._create_human()
        bot = self._create_bot("WatchBot")
        self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": "decisions"})
        alerts = self.open_alerts()

        def send(text: str) -> int:
            return self.req("POST", "/api/messages", {"from_id": bot, "to_id": human_id, "text": text}, status=201)["id"]

        first = send("[장애] 검색")
        self.assertGreater(alerts.next_event()[1]["id"], first)
        send("[장애] 검색")
        alerts.assert_no_event(0.25)
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "UPDATE hub_open_incidents SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-7 hours')"
            )
            conn.commit()
        finally:
            conn.close()
        again = send("[장애] 검색")
        self.assertGreater(alerts.next_event()[1]["id"], again)

        unknown = send("[장애해소] 이름이 다른 서비스")
        self.assertGreater(alerts.next_event()[1]["id"], unknown)
        send("[장애해소] 이름이 다른 서비스")
        alerts.assert_no_event(0.25)

    def test_review_wait_rings_in_focus_not_in_decisions(self) -> None:
        bot = self._create_bot("Worker")
        for mode, rings in (("decisions", False), ("focus", True)):
            self.req("PATCH", f"/api/peers/{bot}", {"notify_mode": mode})
            task = self.req("POST", "/api/tasks", {"title": f"검토 {mode}", "assignees": [bot]}, status=201)
            task_id = (task.get("task") or task)["id"]
            alerts = self.open_alerts()
            self.req("PATCH", f"/api/tasks/{task_id}", {"status": "review", "by": bot})
            if rings:
                self.assertEqual(alerts.next_event()[0], "task_review")
            else:
                alerts.assert_no_event(0.25)

    def test_web_four_tier_pill_contract(self) -> None:
        html = (REPO_ROOT / "dashboard.html").read_text(encoding="utf-8")
        self.assertIn("ktm-notify-mode-seg", html)
        self.assertIn("setPeerNotifyMode", html)
        self.assertIn("syncNotifyModeSegmentedControl", html)
        self.assertNotIn("<select id=\"ktmNotifyMode", html)


class WatchedHostOutageTests(NotifyModeBrokerCase):
    """A watched host rings once when it goes silent and once when it is back."""

    extra_env = {"OUTAGE_OFFLINE_THRESHOLD_MS": "1500"}

    def _set_host(self, host_id: str, status: str, seen: str) -> None:
        conn = sqlite3.connect(self.db_path, timeout=5)
        try:
            conn.execute(
                "UPDATE peers SET status = ?, last_seen = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) WHERE id = ?",
                (status, seen, host_id),
            )
            conn.commit()
        finally:
            conn.close()

    def _sweep(self) -> None:
        time.sleep(1.6)  # hub uptime must pass the threshold too
        self.req("GET", "/api/peers")

    def test_watched_host_rings_once_per_transition(self) -> None:
        self._create_human()
        watched = self._create_bot("Mac-Host")
        ignored = self._create_bot("Sleepy-Host")
        self.req("PATCH", "/api/hubbot/notify-mode", {"notify_mode": "decisions"})
        self.req("PATCH", "/api/settings", {"outage_watch_host_ids": ["nope"]}, status=400)
        saved = self.req("PATCH", "/api/settings", {"outage_watch_host_ids": [watched]})
        self.assertEqual(saved["outage_watch_host_ids"], [watched])
        alerts = self.open_alerts()
        for host in (watched, ignored):
            self._set_host(host, "offline", "-1 hours")

        self._sweep()
        ev, payload, _ = alerts.next_event()
        self.assertEqual(ev, "message")
        self.assertTrue(payload["text"].startswith("[장애] Mac-Host 연결\n0분째"), payload["text"])
        self._sweep()
        alerts.assert_no_event(0.25)

        self._set_host(watched, "online", "0 seconds")
        self._sweep()
        self.assertTrue(alerts.next_event()[1]["text"].startswith("[장애해소] Mac-Host 연결"))
        self._sweep()
        alerts.assert_no_event(0.25)


if __name__ == "__main__":
    unittest.main()
