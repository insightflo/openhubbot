"""Live broker and dashboard tests for group-room reply auto-recipient routing."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
TOKEN = "test-group-reply-auto-recipient-token"
FORBIDDEN_DOM_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate, timeout: float = 8.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception:
            pass
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description}")


def _extract_scripts(html: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"<script\b[^>]*>([\s\S]*?)</script>", html, re.IGNORECASE)]


def _extract_js_function(source: str, func_name: str) -> str:
    marker = f"function {func_name}("
    start = source.index(marker)
    brace_start = source.index("{", start)
    depth = 0
    in_single = False
    in_double = False
    in_template = False
    escaped = False
    idx = brace_start
    while idx < len(source):
        ch = source[idx]
        if escaped:
            escaped = False
        elif ch == "\\" and (in_single or in_double or in_template):
            escaped = True
        elif in_single:
            if ch == "'":
                in_single = False
        elif in_double:
            if ch == '"':
                in_double = False
        elif in_template:
            if ch == "`":
                in_template = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "`":
                in_template = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return source[start : idx + 1]
        idx += 1
    raise AssertionError(f"unterminated function {func_name}")


def _run_node_json(js_body: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise unittest.SkipTest("node is required for dashboard behavioral checks")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
        fh.write(js_body)
        fh.flush()
        proc = subprocess.run([node, fh.name], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AssertionError(f"Node execution failed (rc={proc.returncode}):\n{proc.stderr}")
    return json.loads(proc.stdout)


class LiveBrokerGroupReplyAutoRecipientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = os.environ.copy()
        env.update(
            {
                "CLAUDE_PEERS_PORT": str(cls.port),
                "CLAUDE_PEERS_HOST": "127.0.0.1",
                "CLAUDE_PEERS_DB": str(cls.root / "peers.db"),
                "CLAUDE_PEERS_HUB_TOKEN": TOKEN,
            }
        )
        cls.broker = subprocess.Popen(
            [bun, str(BROKER_PATH)],
            cwd=REPO_ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            _wait_for(cls._health_ok, timeout=8.0, description="broker health")
        except Exception:
            cls._stop_broker()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.tmp.cleanup()

    @classmethod
    def _stop_broker(cls) -> None:
        if getattr(cls, "broker", None) is not None and cls.broker.poll() is None:
            cls.broker.terminate()
            try:
                cls.broker.wait(timeout=4)
            except subprocess.TimeoutExpired:
                cls.broker.kill()
                cls.broker.wait(timeout=2)

    @classmethod
    def _health_ok(cls) -> bool:
        try:
            with urllib.request.urlopen(f"{cls.base}/health", timeout=0.4) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _request(self, method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            status = exc.code
        try:
            payload = json.loads(raw or "{}")
        except json.JSONDecodeError:
            payload = {"raw": raw}
        return status, payload

    def _create_peer(self, alias: str, role: str) -> str:
        status, payload = self._request(
            "POST",
            "/api/peers",
            {"alias": alias, "kind": "peer", "role": role, "summary": f"{alias} peer"},
        )
        self.assertEqual(status, 201, payload)
        return str(payload["id"])

    def _create_room(self, room_id: str, name: str, members: list[str]) -> None:
        status, payload = self._request(
            "POST",
            "/api/rooms",
            {"id": room_id, "name": name, "members": members},
        )
        self.assertEqual(status, 201, payload)

    def _poll(self, peer_id: str) -> list[dict]:
        status, payload = self._request("POST", "/poll-messages", {"id": peer_id, "mark_delivered": True})
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def test_api_messages_group_room_auto_routes_only_to_parent_sender(self) -> None:
        human_id = self._create_peer("AutoRouteHuman1", "human")
        bot_a = self._create_peer("AutoRouteBotA1", "bot")
        bot_b = self._create_peer("AutoRouteBotB1", "bot")
        room_id = "grp:reply-auto-route-1"
        self._create_room(room_id, "Reply Auto Room", [bot_a, bot_b])

        st, parent = self._request(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": human_id, "room_id": room_id, "text": "Status update from Bot A", "auto_task": False},
        )
        self.assertEqual(st, 201, parent)
        parent_id = int(parent["id"])

        # 1) Omitted to_id
        st1, res1 = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "room_id": room_id, "reply_to_id": parent_id, "text": "Follow up omitted", "auto_task": False},
        )
        self.assertEqual(st1, 201, res1)
        self.assertEqual(res1["to_id"], bot_a)
        self.assertEqual(res1["room_id"], room_id)
        self.assertEqual(res1["reply_to_id"], parent_id)

        # 2) Empty string to_id
        st2, res2 = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": "", "room_id": room_id, "reply_to_id": parent_id, "text": "Follow up empty", "auto_task": False},
        )
        self.assertEqual(st2, 201, res2)
        self.assertEqual(res2["to_id"], bot_a)
        self.assertEqual(res2["room_id"], room_id)

        # 3) to_id == room_id
        st3, res3 = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": room_id, "room_id": room_id, "reply_to_id": parent_id, "text": "Follow up room eq", "auto_task": False},
        )
        self.assertEqual(st3, 201, res3)
        self.assertEqual(res3["to_id"], bot_a)
        self.assertEqual(res3["room_id"], room_id)

        bot_a_inbox = self._poll(bot_a)
        bot_b_inbox = self._poll(bot_b)
        self.assertEqual(
            [m["text"] for m in bot_a_inbox],
            ["Follow up omitted", "Follow up empty", "Follow up room eq"],
        )
        self.assertEqual(bot_b_inbox, [])

    def test_api_messages_task_room_auto_routes_only_to_parent_sender(self) -> None:
        human_id = self._create_peer("AutoTaskHuman", "human")
        bot_a = self._create_peer("AutoTaskBotA", "bot")
        bot_b = self._create_peer("AutoTaskBotB", "bot")

        st, task_resp = self._request(
            "POST",
            "/api/tasks",
            {"title": "Reply auto-route task", "assignees": [bot_a, bot_b]},
        )
        self.assertEqual(st, 201, task_resp)
        task_id = int(task_resp["task"]["id"])
        task_room = f"task:{task_id}"

        st, parent = self._request(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": human_id, "room_id": task_room, "text": "Task progress from Bot A", "auto_task": False},
        )
        self.assertEqual(st, 201, parent)
        parent_id = int(parent["id"])

        st_omit, res_omit = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "room_id": task_room, "reply_to_id": parent_id, "text": "Task reply omitted", "auto_task": False},
        )
        self.assertEqual(st_omit, 201, res_omit)
        self.assertEqual(res_omit["to_id"], bot_a)
        self.assertEqual(res_omit["room_id"], task_room)

        st_eq, res_eq = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": task_room, "room_id": task_room, "reply_to_id": parent_id, "text": "Task reply eq", "auto_task": False},
        )
        self.assertEqual(st_eq, 201, res_eq)
        self.assertEqual(res_eq["to_id"], bot_a)
        self.assertEqual(res_eq["room_id"], task_room)

        self.assertEqual([m["text"] for m in self._poll(bot_a)], ["Task reply omitted", "Task reply eq"])
        self.assertEqual(self._poll(bot_b), [])

    def test_api_messages_explicit_to_id_and_to_ids_override_reply_parent(self) -> None:
        human_id = self._create_peer("OverrideHuman", "human")
        bot_a = self._create_peer("OverrideBotA", "bot")
        bot_b = self._create_peer("OverrideBotB", "bot")
        bot_c = self._create_peer("OverrideBotC", "bot")
        room_id = "grp:reply-override"
        self._create_room(room_id, "Override Room", [bot_a, bot_b, bot_c])

        st, parent = self._request(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": human_id, "room_id": room_id, "text": "Parent from Bot A", "auto_task": False},
        )
        self.assertEqual(st, 201, parent)
        parent_id = int(parent["id"])

        # Explicit to_id overrides parent sender
        st_single, res_single = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": bot_b, "room_id": room_id, "reply_to_id": parent_id, "text": "Redirect to B", "auto_task": False},
        )
        self.assertEqual(st_single, 201, res_single)
        self.assertEqual(res_single["to_id"], bot_b)

        # Explicit to_ids overrides parent sender
        st_multi, res_multi = self._request(
            "POST",
            "/api/messages",
            {
                "from_id": human_id,
                "to_ids": [bot_b, bot_c],
                "room_id": room_id,
                "reply_to_id": parent_id,
                "text": "Redirect to B and C",
                "auto_task": False,
            },
        )
        self.assertEqual(st_multi, 201, res_multi)
        self.assertEqual(res_multi["count"], 2)
        self.assertEqual({row["to_id"] for row in res_multi["sent"]}, {bot_b, bot_c})

        self.assertEqual(self._poll(bot_a), [])
        self.assertEqual([m["text"] for m in self._poll(bot_b)], ["Redirect to B", "Redirect to B and C"])
        self.assertEqual([m["text"] for m in self._poll(bot_c)], ["Redirect to B and C"])

    def test_api_messages_self_reply_without_to_id_returns_400(self) -> None:
        human_id = self._create_peer("SelfReplyHuman", "human")
        bot_a = self._create_peer("SelfReplyBotA", "bot")
        room_id = "grp:reply-self-guard"
        self._create_room(room_id, "Self Guard Room", [bot_a])

        st, own_msg = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": bot_a, "room_id": room_id, "text": "Human message", "auto_task": False},
        )
        self.assertEqual(st, 201, own_msg)
        own_msg_id = int(own_msg["id"])

        # Same human sender replying to own message with omitted to_id -> 400
        st_omit, res_omit = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "room_id": room_id, "reply_to_id": own_msg_id, "text": "Self reply omitted", "auto_task": False},
        )
        self.assertEqual(st_omit, 400, res_omit)

        # Same human sender replying to own message with to_id == room_id -> 400
        st_eq, res_eq = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": room_id, "room_id": room_id, "reply_to_id": own_msg_id, "text": "Self reply eq", "auto_task": False},
        )
        self.assertEqual(st_eq, 400, res_eq)

        # Dashboard sender replying to own dashboard message -> 400
        st_dash, dash_msg = self._request(
            "POST",
            "/api/messages",
            {"to_id": bot_a, "room_id": room_id, "text": "Dashboard message", "auto_task": False},
        )
        self.assertEqual(st_dash, 201, dash_msg)
        st_dash_self, res_dash_self = self._request(
            "POST",
            "/api/messages",
            {"room_id": room_id, "reply_to_id": int(dash_msg["id"]), "text": "Dashboard self reply", "auto_task": False},
        )
        self.assertEqual(st_dash_self, 400, res_dash_self)
        self.assertEqual(self._poll(human_id), [])

    def test_api_messages_cross_room_reply_to_id_returns_400_and_never_leaks(self) -> None:
        human_id = self._create_peer("CrossRoomHuman", "human")
        bot_a = self._create_peer("CrossRoomBotA", "bot")
        bot_b = self._create_peer("CrossRoomBotB", "bot")
        room_a = "grp:cross-room-alpha"
        room_b = "grp:cross-room-beta"
        self._create_room(room_a, "Alpha", [bot_a])
        self._create_room(room_b, "Beta", [bot_b])

        st, parent_a = self._request(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": human_id, "room_id": room_a, "text": "Message in Alpha", "auto_task": False},
        )
        self.assertEqual(st, 201, parent_a)
        parent_a_id = int(parent_a["id"])

        st_omit, res_omit = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "room_id": room_b, "reply_to_id": parent_a_id, "text": "Cross room omitted", "auto_task": False},
        )
        self.assertEqual(st_omit, 400, res_omit)

        st_eq, res_eq = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": room_b, "room_id": room_b, "reply_to_id": parent_a_id, "text": "Cross room eq", "auto_task": False},
        )
        self.assertEqual(st_eq, 400, res_eq)

        self.assertEqual(self._poll(bot_a), [])
        self.assertEqual(self._poll(bot_b), [])

    def test_api_messages_muted_parent_sender_returns_409(self) -> None:
        human_id = self._create_peer("MutedGuardHuman", "human")
        bot_muted = self._create_peer("MutedGuardBot", "bot")
        room_id = "grp:reply-muted-guard"
        self._create_room(room_id, "Muted Guard Room", [bot_muted])

        st, parent = self._request(
            "POST",
            "/api/messages",
            {"from_id": bot_muted, "to_id": human_id, "room_id": room_id, "text": "Before mute", "auto_task": False},
        )
        self.assertEqual(st, 201, parent)

        st_mute, mute_resp = self._request("PATCH", f"/api/peers/{bot_muted}", {"muted": True})
        self.assertEqual(st_mute, 200, mute_resp)

        st_reply, reply_resp = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "room_id": room_id, "reply_to_id": int(parent["id"]), "text": "Reply while muted", "auto_task": False},
        )
        self.assertEqual(st_reply, 409, reply_resp)
        self.assertEqual(reply_resp.get("error"), "peer_muted")

    def test_send_message_auto_routes_to_parent_sender_and_enforces_guards(self) -> None:
        bot_a = self._create_peer("SendMsgBotA", "bot")
        bot_b = self._create_peer("SendMsgBotB", "bot")
        bot_c = self._create_peer("SendMsgBotC", "bot")
        room_id = "grp:send-msg-reply-auto"
        other_room = "grp:send-msg-other"
        self._create_room(room_id, "SendMsg Auto Room", [bot_a, bot_b, bot_c])
        self._create_room(other_room, "SendMsg Other Room", [bot_b, bot_c])

        st, parent = self._request(
            "POST",
            "/api/messages",
            {"from_id": bot_a, "to_id": bot_b, "room_id": room_id, "text": "Need input in group", "auto_task": False},
        )
        self.assertEqual(st, 201, parent)
        parent_id = int(parent["id"])
        # Clear bot_b initial inbox
        self._poll(bot_b)

        # 1) Omitted to_id -> routes to bot_a
        st1, res1 = self._request(
            "POST",
            "/send-message",
            {"from_id": bot_b, "room_id": room_id, "reply_to_id": parent_id, "text": "Send-message reply omitted"},
        )
        self.assertEqual(st1, 200, res1)
        self.assertTrue(res1.get("ok"), res1)
        self.assertEqual(res1.get("to_id"), bot_a)

        # 2) to_id == room_id -> routes to bot_a
        st2, res2 = self._request(
            "POST",
            "/send-message",
            {"from_id": bot_b, "to_id": room_id, "room_id": room_id, "reply_to_id": parent_id, "text": "Send-message reply room eq"},
        )
        self.assertEqual(st2, 200, res2)
        self.assertTrue(res2.get("ok"), res2)
        self.assertEqual(res2.get("to_id"), bot_a)

        # 3) Explicit to_id overrides parent sender
        st3, res3 = self._request(
            "POST",
            "/send-message",
            {"from_id": bot_b, "to_id": bot_c, "room_id": room_id, "reply_to_id": parent_id, "text": "Explicit to C"},
        )
        self.assertEqual(st3, 200, res3)
        self.assertTrue(res3.get("ok"), res3)
        self.assertEqual(res3.get("to_id"), bot_c)

        # 4) Self-reply without to_id rejected
        st4, res4 = self._request(
            "POST",
            "/send-message",
            {"from_id": bot_a, "room_id": room_id, "reply_to_id": parent_id, "text": "Self send-message"},
        )
        self.assertEqual(st4, 200, res4)
        self.assertFalse(res4.get("ok"), res4)

        # 5) Cross-room without to_id rejected
        st5, res5 = self._request(
            "POST",
            "/send-message",
            {"from_id": bot_b, "room_id": other_room, "reply_to_id": parent_id, "text": "Cross-room send-message"},
        )
        self.assertEqual(st5, 200, res5)
        self.assertFalse(res5.get("ok"), res5)

        self.assertEqual(
            [m["text"] for m in self._poll(bot_a)],
            ["Send-message reply omitted", "Send-message reply room eq"],
        )
        self.assertEqual([m["text"] for m in self._poll(bot_c)], ["Explicit to C"])


class DashboardGroupReplyAutoRecipientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")

    def test_all_script_blocks_pass_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required for inline script checks")
        scripts = _extract_scripts(self.html)
        self.assertGreaterEqual(len(scripts), 2)
        for idx, script in enumerate(scripts):
            if not script.strip():
                continue
            with self.subTest(script_index=idx):
                with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
                    fh.write(script)
                    fh.flush()
                    proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
                    self.assertEqual(proc.returncode, 0, f"script[{idx}] failed node --check: {proc.stderr}")

    def test_thread_drawer_passes_root_item_and_introduces_no_xss_sinks(self) -> None:
        fn_reply = _extract_js_function(self.html, "resolveReplyTargetPeerId")
        fn_effective = _extract_js_function(self.html, "resolveEffectiveTargets")
        form_start = self.html.index("if ($('ktmThreadForm'))")
        form_end = self.html.index("// --- R4 UX Controllers", form_start)
        thread_form_block = self.html[form_start:form_end]

        self.assertIn("function resolveEffectiveTargets(textVal, cfg, replyObj = ktmReplyTo)", fn_effective)
        self.assertIn("resolveEffectiveTargets(bodyText, cfg, rootItem || null)", thread_form_block)
        self.assertIn("reply_to_id: activeThreadRootId", thread_form_block)
        self.assertNotIn("sendTargets = [rootItem.fromId]", thread_form_block)
        self.assertNotIn("children[0]", fn_reply)

        for snippet_name, snippet in (
            ("resolveReplyTargetPeerId", fn_reply),
            ("resolveEffectiveTargets", fn_effective),
            ("ktmThreadForm", thread_form_block),
        ):
            for forbidden in FORBIDDEN_DOM_WRITERS:
                self.assertNotIn(forbidden, snippet, f"{forbidden} found in {snippet_name}")

    def test_node_reply_target_and_thread_drawer_routing_behavior(self) -> None:
        fn_reply = _extract_js_function(self.html, "resolveReplyTargetPeerId")
        fn_effective = _extract_js_function(self.html, "resolveEffectiveTargets")

        js = f"""
let __peers = [];
let ktmReplyTo = null;
const hubBotMentionPeerForRoom = () => null;
const text = v => (v == null ? '' : String(v));
const isMeSender = id => id === 'human-1' || id === 'dashboard';
const isHost = p => Boolean(p && p.kind === 'openbot-host');
const isMuted = p => Boolean(p && p.muted);
const peers = () => __peers;
const hostChildren = hostId => __peers.filter(p => p.kind === 'openbot' && p.host_id === hostId);
const peerLabel = p => p.display_name || p.alias || p.id;

{fn_reply}
{fn_effective}

__peers = [
  {{ id: 'human-1', kind: 'peer', role: 'human', alias: 'Me', muted: false }},
  {{ id: 'bot-a', kind: 'peer', role: 'bot', alias: 'Alpha', muted: false }},
  {{ id: 'bot-b', kind: 'peer', role: 'bot', alias: 'Beta', muted: false }},
  {{ id: 'bot-c', kind: 'peer', role: 'bot', alias: 'Gamma', muted: false }},
  {{ id: 'bot-muted', kind: 'peer', role: 'bot', alias: 'MutedBot', muted: true }},
  {{ id: 'host-1', kind: 'openbot-host', role: 'bot', alias: 'MacHost', muted: false }},
  {{ id: 'child-other', kind: 'openbot', role: 'bot', host_id: 'host-1', alias: 'OtherChild', muted: false }},
  {{ id: 'child-inroom', kind: 'openbot', role: 'bot', host_id: 'host-1', alias: 'RoomChild', muted: false }},
  {{ id: 'child-muted', kind: 'openbot', role: 'bot', host_id: 'host-1', alias: 'MutedChild', muted: true }},
];

const grpRoom = {{
  id: 'grp:demo',
  type: 'group',
  members: ['bot-a', 'bot-b', 'bot-muted', 'child-inroom'],
  sendTargets: ['bot-a', 'bot-b', 'child-inroom'],
}};

const roomWithoutHostChild = {{
  id: 'grp:no-host-child',
  type: 'group',
  members: ['bot-a', 'bot-b'],
  sendTargets: ['bot-a', 'bot-b'],
}};

const roomWithMutedHostChild = {{
  id: 'grp:muted-host-child',
  type: 'group',
  members: ['bot-b', 'child-muted'],
  sendTargets: ['bot-b'],
}};

const allMutedRoom = {{
  id: 'grp:all-muted',
  type: 'group',
  members: ['bot-muted'],
  sendTargets: [],
}};

// 1) Thread drawer passes rootItem directly (even while ktmReplyTo points elsewhere)
ktmReplyTo = {{ id: 99, fromId: 'bot-b' }};
const threadRootBotA = {{ id: 10, fromId: 'bot-a', fromMe: false }};
const threadPlain = resolveEffectiveTargets('please inspect this', grpRoom, threadRootBotA);
const threadMention = resolveEffectiveTargets('@Beta take over', grpRoom, threadRootBotA);
const threadAllEn = resolveEffectiveTargets('@all review together', grpRoom, threadRootBotA);
const threadAllKo = resolveEffectiveTargets('@전체 확인 부탁', grpRoom, threadRootBotA);
const threadNullDoesNotLeakKtm = resolveEffectiveTargets('plain msg', grpRoom, null);

// 2) Backward-compatible 2-arg call still uses ktmReplyTo
const mainComposerReply = resolveEffectiveTargets('main reply', grpRoom);

// 3) Host parent resolves ONLY to child inside room sendTargets (never cross-room child-other)
const hostInRoom = resolveReplyTargetPeerId({{ id: 20, fromId: 'host-1' }}, grpRoom);
const hostNoMemberChild = resolveReplyTargetPeerId({{ id: 21, fromId: 'host-1' }}, roomWithoutHostChild);
const hostNoMemberEffective = resolveEffectiveTargets('reply to host', roomWithoutHostChild, {{ id: 21, fromId: 'host-1' }});
const hostMutedChild = resolveReplyTargetPeerId({{ id: 22, fromId: 'host-1' }}, roomWithMutedHostChild);
const hostMutedEffective = resolveEffectiveTargets('reply to host', roomWithMutedHostChild, {{ id: 22, fromId: 'host-1' }});

// 4) Muted normal peer falls back to null -> room scope (no 409 peer_muted)
const mutedPeerId = resolveReplyTargetPeerId({{ id: 30, fromId: 'bot-muted' }}, grpRoom);
const mutedPeerEffective = resolveEffectiveTargets('reply to muted', grpRoom, {{ id: 30, fromId: 'bot-muted' }});
const allMutedEffective = resolveEffectiveTargets('reply when all muted', allMutedRoom, {{ id: 31, fromId: 'bot-muted' }});

// 5) Non-member peer in a room with active sendTargets falls back to room scope
const externalPeerId = resolveReplyTargetPeerId({{ id: 40, fromId: 'bot-c' }}, grpRoom);
const externalPeerEffective = resolveEffectiveTargets('reply to external', grpRoom, {{ id: 40, fromId: 'bot-c' }});

// 6) Self message falls back to room scope
const selfPeerId = resolveReplyTargetPeerId({{ id: 50, fromId: 'human-1' }}, grpRoom);
const selfEffective = resolveEffectiveTargets('reply to self', grpRoom, {{ id: 50, fromId: 'human-1' }});

process.stdout.write(JSON.stringify({{
  threadPlain,
  threadMention,
  threadAllEn,
  threadAllKo,
  threadNullDoesNotLeakKtm,
  mainComposerReply,
  hostInRoom,
  hostNoMemberChild,
  hostNoMemberEffective,
  hostMutedChild,
  hostMutedEffective,
  mutedPeerId,
  mutedPeerEffective,
  allMutedEffective,
  externalPeerId,
  externalPeerEffective,
  selfPeerId,
  selfEffective,
}}));
"""
        out = _run_node_json(js)

        self.assertEqual(out["threadPlain"], {"targets": ["bot-a"], "mentioned": False, "replyScoped": True})
        self.assertEqual(out["threadMention"], {"targets": ["bot-b"], "mentioned": True, "replyScoped": False})
        self.assertEqual(
            out["threadAllEn"],
            {"targets": ["bot-a", "bot-b", "child-inroom"], "mentioned": False, "replyScoped": False},
        )
        self.assertEqual(
            out["threadAllKo"],
            {"targets": ["bot-a", "bot-b", "child-inroom"], "mentioned": False, "replyScoped": False},
        )
        self.assertEqual(
            out["threadNullDoesNotLeakKtm"],
            {"targets": ["bot-a", "bot-b", "child-inroom"], "mentioned": False, "replyScoped": False},
        )
        self.assertEqual(out["mainComposerReply"], {"targets": ["bot-b"], "mentioned": False, "replyScoped": True})

        self.assertEqual(out["hostInRoom"], "child-inroom")
        self.assertIsNone(out["hostNoMemberChild"])
        self.assertEqual(
            out["hostNoMemberEffective"],
            {"targets": ["bot-a", "bot-b"], "mentioned": False, "replyScoped": False},
        )
        self.assertIsNone(out["hostMutedChild"])
        self.assertEqual(
            out["hostMutedEffective"],
            {"targets": ["bot-b"], "mentioned": False, "replyScoped": False},
        )

        self.assertIsNone(out["mutedPeerId"])
        self.assertEqual(
            out["mutedPeerEffective"],
            {"targets": ["bot-a", "bot-b", "child-inroom"], "mentioned": False, "replyScoped": False},
        )
        self.assertEqual(
            out["allMutedEffective"],
            {"targets": [], "mentioned": False, "replyScoped": False},
        )

        self.assertIsNone(out["externalPeerId"])
        self.assertEqual(
            out["externalPeerEffective"],
            {"targets": ["bot-a", "bot-b", "child-inroom"], "mentioned": False, "replyScoped": False},
        )

        self.assertIsNone(out["selfPeerId"])
        self.assertEqual(
            out["selfEffective"],
            {"targets": ["bot-a", "bot-b", "child-inroom"], "mentioned": False, "replyScoped": False},
        )


if __name__ == "__main__":
    unittest.main()
