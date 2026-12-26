"""HubBot calls inside topic/group rooms: web composer + live broker routing.

Covers the CEO request "허브봇도 주제방에서 부를수 있게 추가해":

1. Web dashboard: the @-mention picker (`mentionCandidatesForRoom`) and the
   send-target resolver (`resolveEffectiveTargets`) include and resolve the
   virtual HubBot peer (`@허브봇` / `@hubbot`) in `grp:` and `task:` rooms while
   leaving `peers()`/`botPeers()` untouched (all/peer_pair rooms excluded).
2. Live broker: `POST /api/messages` with `room_id: "grp:..."` and
   `to_ids: ["hubbot"]` (and mixed `["hubbot", "<real-bot>"]`) stores the human
   message in the topic room (NOT `direct:hubbot`) without `PeerNotFoundError`;
   the HubBot turn payload carries `scope_room_id` and the reply is written back
   into the topic room. The legacy `direct:hubbot` DM behavior is regression
   tested with the same live broker.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"
DASHBOARD_PATH = REPO_ROOT / "dashboard.html"
COMPOSER_JS_PATH = REPO_ROOT / "web" / "dashboard" / "js" / "37-messenger-composer.js"
TOKEN = "test-hubbot-topic-room-token"

MOCK_CLI_STATUS_JSON = json.dumps(
    {
        "codex": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "claude": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
        "grok": {"installed": False, "logged_in": False, "detail": "CLI 미설치"},
    }
)

FORBIDDEN_DOM_WRITERS = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(predicate, timeout: float = 10.0, interval: float = 0.05, description: str = "condition"):
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001 - poll loop keeps last error for the timeout message
            last_error = exc
        time.sleep(interval)
    raise AssertionError(f"timed out waiting for {description} (last error: {last_error!r})")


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


class RustSidecarStub:
    """Loopback stand-in for the `peers-hubbot` Rust sidecar.

    Records every `/internal/turn` payload (so tests can assert `scope_room_id`)
    and answers with a deterministic reply. Unknown paths get a benign
    `{"ok": true, "silent": true}` so background probes stay quiet.
    """

    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.turn_requests: list[dict] = []
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                body = json.dumps({"ok": True, "silent": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    payload = {"raw": raw.decode("utf-8", errors="replace")}
                if self.path.startswith("/internal/turn"):
                    with outer.lock:
                        outer.turn_requests.append(payload)
                    response = {"ok": True, "text": outer.reply_text}
                else:
                    response = {"ok": True, "silent": True}
                encoded = json.dumps(response).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.httpd.server_address[:2]
        self.base_url = f"http://127.0.0.1:{port}"

    def turns(self) -> list[dict]:
        with self.lock:
            return list(self.turn_requests)

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class HubBotTopicRoomComposerTests(unittest.TestCase):
    """Node-driven behavior checks for the built dashboard composer functions."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = DASHBOARD_PATH.read_text(encoding="utf-8")
        cls.composer = COMPOSER_JS_PATH.read_text(encoding="utf-8")

    def _composer_js(self) -> str:
        fn_helper = _extract_js_function(self.html, "hubBotMentionPeerForRoom")
        fn_candidates = _extract_js_function(self.html, "mentionCandidatesForRoom")
        fn_reply = _extract_js_function(self.html, "resolveReplyTargetPeerId")
        fn_effective = _extract_js_function(self.html, "resolveEffectiveTargets")
        return f"{fn_helper}\n{fn_candidates}\n{fn_reply}\n{fn_effective}\n"

    def test_composer_functions_pass_node_check(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is required")
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as fh:
            fh.write(self._composer_js())
            fh.flush()
            proc = subprocess.run([node, "--check", fh.name], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_composer_source_introduces_no_dom_writer_sinks(self) -> None:
        for snippet_name, snippet in (
            ("hubBotMentionPeerForRoom", _extract_js_function(self.composer, "hubBotMentionPeerForRoom")),
            ("mentionCandidatesForRoom", _extract_js_function(self.composer, "mentionCandidatesForRoom")),
            ("resolveEffectiveTargets", _extract_js_function(self.composer, "resolveEffectiveTargets")),
        ):
            for forbidden in FORBIDDEN_DOM_WRITERS:
                self.assertNotIn(forbidden, snippet, f"{forbidden} found in {snippet_name}")
        # The virtual peer is resolved through peerOrHubBotById (not peers()).
        self.assertIn("peerOrHubBotById('hubbot')", self.composer)
        self.assertNotIn("botPeers().push", self.composer)

    def test_mention_picker_and_target_resolver_include_hubbot_in_topic_rooms(self) -> None:
        result = _run_node_json(
            """
let __peers = [];
let __hubBotSnapshot = null;
let ktmReplyTo = null;
const text = v => (v == null ? '' : String(v));
const t = (ko, en) => ko;
const peers = () => __peers;
const online = p => Boolean(p && (p.status || 'online') !== 'offline');
const isMuted = p => Boolean(p && p.muted);
const isMeSender = id => id === 'human-1' || id === 'dashboard';
const isHost = p => Boolean(p && p.kind === 'openbot-host');
const hostChildren = hostId => __peers.filter(p => p.kind === 'openbot' && p.host_id === hostId);
const peerLabel = p => !p ? '' : (p.alias_custom && text(p.alias).trim() ? text(p.alias).trim() : text(p.alias || p.id));
const colorForEndpoint = () => '#2dd4bf';
const hubBotSnapshot = () => __hubBotSnapshot;
function hubBotPeer(hb) {
  if (!hb) return null;
  return { id: 'hubbot', alias: hb.display_name, alias_custom: true, name: hb.display_name,
           display_name: hb.display_name, kind: 'hubbot', role: 'hubbot', status: 'online', muted: false };
}
function peerOrHubBotById(id) {
  const key = text(id);
  const peer = peers().find(candidate => candidate.id === key);
  if (peer) return peer;
  if (key === 'hubbot') return hubBotSnapshot() ? hubBotPeer(hubBotSnapshot()) : null;
  return null;
}

""" + self._composer_js() + """

__peers = [
  { id: 'human-1', kind: 'peer', role: 'human', alias: 'Me', muted: false },
  { id: 'bot-a', kind: 'peer', role: 'bot', alias: 'Alpha', muted: false },
  { id: 'bot-b', kind: 'peer', role: 'bot', alias: 'Beta', muted: false },
];
__hubBotSnapshot = { display_name: '허브봇', online: true, activity: 'idle' };

const grpRoom = { id: 'grp:launch', type: 'group', members: ['bot-a', 'bot-b'], sendTargets: ['bot-a', 'bot-b'] };
const taskRoom = { id: 'task:7', type: 'group', isTaskRoom: true, members: ['bot-a'], sendTargets: ['bot-a'] };
const allRoom = { id: 'all', type: 'all', members: ['bot-a', 'bot-b'], sendTargets: ['bot-a', 'bot-b'] };
const pairRoom = { id: 'peer:human-1:bot-a', type: 'peer_pair', members: ['human-1', 'bot-a'], sendTargets: ['bot-a'] };

const out = {};

// 1) Mention picker: HubBot candidate appears in grp: and task: rooms.
out.grpHubBotCandidate = mentionCandidatesForRoom(grpRoom).find(item => item.id === 'hubbot') || null;
out.taskHubBotCandidate = mentionCandidatesForRoom(taskRoom).find(item => item.id === 'hubbot') || null;
out.allHubBotCandidate = mentionCandidatesForRoom(allRoom).find(item => item.id === 'hubbot') || null;
out.pairHubBotCandidate = mentionCandidatesForRoom(pairRoom).find(item => item.id === 'hubbot') || null;

// 2) Picker queries find @허브봇 / @hubbot and never duplicate the candidate.
out.queryKo = mentionCandidatesForRoom(grpRoom, '허브').filter(item => item.id === 'hubbot').length;
out.queryEn = mentionCandidatesForRoom(grpRoom, 'hub').filter(item => item.id === 'hubbot').length;
out.queryMiss = mentionCandidatesForRoom(grpRoom, 'nomatch').filter(item => item.id === 'hubbot').length;
out.grpCandidates = mentionCandidatesForRoom(grpRoom).map(item => item.id);

// 3) Target resolver: @허브봇 and @hubbot resolve to the virtual peer id.
out.resolveKo = resolveEffectiveTargets('@허브봇 확인해줘', grpRoom);
out.resolveEn = resolveEffectiveTargets('@hubbot check this', grpRoom);
out.resolveTaskKo = resolveEffectiveTargets('@허브봇 진행 상황 요약', taskRoom);
out.resolveMulti = resolveEffectiveTargets('@허브봇 @Alpha 확인해줘', grpRoom);
out.resolveAllRoomKo = resolveEffectiveTargets('@허브봇 확인해줘', allRoom);
out.resolvePlainGrp = resolveEffectiveTargets('일반 메시지', grpRoom);
out.resolveKoOnlyBeta = resolveEffectiveTargets('@Beta 담당 준비해줘', grpRoom);

// 4) Without a HubBot snapshot the virtual candidate disappears cleanly.
__hubBotSnapshot = null;
out.noSnapshotCandidate = mentionCandidatesForRoom(grpRoom).find(item => item.id === 'hubbot') || null;
out.noSnapshotResolve = resolveEffectiveTargets('@허브봇 확인해줘', grpRoom);
__hubBotSnapshot = { display_name: '허브봇', online: true, activity: 'idle' };

console.log(JSON.stringify(out));
"""
        )

        hub_candidate = result["grpHubBotCandidate"]
        self.assertIsNotNone(hub_candidate)
        self.assertEqual(hub_candidate["label"], "허브봇")
        self.assertFalse(hub_candidate["isAll"])
        self.assertIsNotNone(result["taskHubBotCandidate"])
        self.assertIsNone(result["allHubBotCandidate"])
        self.assertIsNone(result["pairHubBotCandidate"])

        self.assertEqual(result["queryKo"], 1)
        self.assertEqual(result["queryEn"], 1)
        self.assertEqual(result["queryMiss"], 0)
        # '__all__' stays first; HubBot appears exactly once alongside members.
        self.assertEqual(result["grpCandidates"][0], "__all__")
        self.assertEqual(result["grpCandidates"].count("hubbot"), 1)
        self.assertIn("bot-a", result["grpCandidates"])
        self.assertIn("bot-b", result["grpCandidates"])

        self.assertEqual(result["resolveKo"]["targets"], ["hubbot"])
        self.assertTrue(result["resolveKo"]["mentioned"])
        self.assertFalse(result["resolveKo"]["replyScoped"])
        self.assertEqual(result["resolveEn"]["targets"], ["hubbot"])
        self.assertTrue(result["resolveEn"]["mentioned"])
        self.assertEqual(result["resolveTaskKo"]["targets"], ["hubbot"])
        self.assertEqual(sorted(result["resolveMulti"]["targets"]), ["bot-a", "hubbot"])
        self.assertTrue(result["resolveMulti"]["mentioned"])
        # The all room keeps legacy behavior: no HubBot resolution.
        self.assertEqual(result["resolveAllRoomKo"]["targets"], ["bot-a", "bot-b"])
        self.assertFalse(result["resolveAllRoomKo"]["mentioned"])
        self.assertEqual(result["resolvePlainGrp"]["targets"], ["bot-a", "bot-b"])
        self.assertFalse(result["resolvePlainGrp"]["mentioned"])
        self.assertEqual(result["resolveKoOnlyBeta"]["targets"], ["bot-b"])

        self.assertIsNone(result["noSnapshotCandidate"])
        self.assertEqual(result["noSnapshotResolve"]["targets"], ["bot-a", "bot-b"])


class LiveBrokerHubBotTopicRoomTests(unittest.TestCase):
    """Live broker + stub Rust sidecar: topic-room scoped HubBot calls."""

    @classmethod
    def setUpClass(cls) -> None:
        bun = shutil.which("bun")
        if bun is None:
            raise unittest.SkipTest("bun is required for live broker tests")
        cls.sidecar = RustSidecarStub("주제방 스코프 답변입니다.")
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
                "HUBBOT_RUST_URL": cls.sidecar.base_url,
                "HUBBOT_INPUT_COALESCE_MS": "0",
                "HUBBOT_WATCHDOG_INTERVAL_MS": "0",
                "HUBBOT_ROUTINE_INTERVAL_MS": "0",
                "HUBBOT_CLI_PROBE_MOCK": MOCK_CLI_STATUS_JSON,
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
            _wait_for(cls._health_ok, timeout=10.0, description="broker health")
        except Exception:
            cls._stop_broker()
            cls.sidecar.close()
            cls.tmp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop_broker()
        cls.sidecar.close()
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
            with urllib.request.urlopen(req, timeout=10) as resp:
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

    def _messages(self, room_id: str) -> list[dict]:
        status, payload = self._request(
            "GET",
            f"/api/messages?room_id={urllib.parse.quote(room_id)}&limit=200",
        )
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def _poll(self, peer_id: str) -> list[dict]:
        status, payload = self._request("POST", "/poll-messages", {"id": peer_id, "mark_delivered": True})
        self.assertEqual(status, 200, payload)
        return list(payload.get("messages") or [])

    def _wait_hubbot_reply(self, room_id: str, user_message_id: int, timeout: float = 10.0) -> dict:
        def find() -> dict | None:
            for message in self._messages(room_id):
                if message.get("from_id") == "hubbot" and message.get("reply_to_id") == user_message_id:
                    return message
            return None

        return _wait_for(find, timeout=timeout, description=f"HubBot reply in {room_id}")

    def test_api_messages_grp_room_to_ids_hubbot_only_stays_in_room(self) -> None:
        human_id = self._create_peer("TopicHuman1", "human")
        room_id = "grp:hubbot-topic-1"
        self._create_room(room_id, "허브봇 주제방", [human_id])

        status, payload = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_ids": ["hubbot"], "room_id": room_id, "text": "@허브봇 이번 스프린트 상황 요약해줘"},
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload.get("ok"), payload)
        sent = list(payload.get("sent") or [])
        self.assertEqual(payload.get("count"), 1)
        self.assertEqual([entry.get("to_id") for entry in sent], ["hubbot"])
        self.assertEqual(sent[0].get("room_id"), room_id)

        # The human message is stored in the topic room, NOT direct:hubbot.
        room_messages = self._messages(room_id)
        human_rows = [m for m in room_messages if m["from_id"] == human_id]
        self.assertEqual(len(human_rows), 1, room_messages)
        self.assertEqual(human_rows[0]["from_id"], human_id)
        self.assertEqual(human_rows[0]["to_id"], "hubbot")
        user_message_id = int(human_rows[0]["id"])
        self.assertEqual(
            [m for m in self._messages("direct:hubbot")],
            [],
            "topic-room hubbot call must not leak into the DM room",
        )

        # The Rust turn payload is scoped to the topic room.
        turns = _wait_for(
            lambda: [t for t in self.sidecar.turns() if t.get("scope_room_id") == room_id] or None,
            timeout=10.0,
            description=f"scoped /internal/turn for {room_id}",
        )
        turn = turns[0]
        self.assertEqual(turn.get("sender_id"), human_id)
        self.assertEqual(turn.get("text"), "@허브봇 이번 스프린트 상황 요약해줘")
        self.assertEqual(turn.get("message_id"), user_message_id)
        self.assertEqual(turn.get("scope_room_id"), room_id)
        history = list(turn.get("history") or [])
        # Issue #224: the current turn is carried by `text`/`message_id` and
        # must not be duplicated inside history.
        self.assertNotIn(user_message_id, [entry.get("id") for entry in history], history)
        # Scoped history may only carry rows stored in this topic room.
        room_row_ids = {int(m["id"]) for m in room_messages}
        self.assertTrue(
            all(entry.get("id") in room_row_ids for entry in history),
            f"scoped history leaked non-topic-room messages: {history}",
        )

        # HubBot's reply lands in the same topic room.
        reply = self._wait_hubbot_reply(room_id, user_message_id)
        self.assertEqual(reply.get("text"), "주제방 스코프 답변입니다.")
        self.assertEqual(
            [m for m in self._messages(room_id) if m["from_id"] == "hubbot" and m.get("reply_to_id") == user_message_id],
            [reply],
        )

    def _room(self, room_id: str) -> dict:
        status, payload = self._request("GET", "/api/rooms")
        self.assertEqual(status, 200, payload)
        return next(room for room in payload["rooms"] if room["id"] == room_id)

    def test_grp_room_without_a_bot_lists_hubbot_until_a_bot_is_there(self) -> None:
        """A room of people only must have someone who receives plain messages."""
        human_id = self._create_peer("TopicHuman5", "human")
        bot_id = self._create_peer("TopicBot5", "openbot")
        room_id = "grp:people-only"
        self._create_room(room_id, "새 업무방", [human_id])
        self.assertEqual(self._room(room_id)["members"], [human_id, "hubbot"])

        # A reader never changes what was stored: once a bot is a member, the
        # room is exactly the list the person chose.
        status, payload = self._request("PATCH", f"/api/rooms/{urllib.parse.quote(room_id)}", {"members": [human_id, bot_id]})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["members"], [human_id, bot_id])

        # Its only bot is removed: HubBot answers again.
        status, payload = self._request("DELETE", f"/api/peers/{bot_id}")
        self.assertEqual(status, 200, payload)
        self.assertEqual(self._room(room_id)["members"], [human_id, bot_id, "hubbot"])

    def test_a_host_is_not_someone_who_answers_in_a_room(self) -> None:
        human_id = self._create_peer("TopicHuman7", "human")
        status, host = self._request(
            "POST",
            "/register",
            {
                "pid": os.getpid(), "parent_pid": 1, "logical_name": "TopicHost7", "cwd": "/host/topic7",
                "git_root": None, "tty": None, "summary": "OpenBot host", "kind": "openbot-host", "agents": [],
            },
        )
        self.assertEqual(status, 200, host)
        host_id = host["id"]
        self._create_room("grp:host-only", "새 업무방", [human_id, host_id])
        self.assertEqual(self._room("grp:host-only")["members"], [human_id, host_id, "hubbot"])

    def test_dispatched_task_makes_its_owner_a_member_of_the_group_room(self) -> None:
        human_id = self._create_peer("TopicHuman6", "human")
        bot_id = self._create_peer("TopicBot6", "openbot")
        room_id = "grp:work-room"
        self._create_room(room_id, "업무방", [human_id, "hubbot"])
        status, payload = self._request(
            "POST",
            "/api/tasks",
            {
                "title": "첫 업무", "assignees": [bot_id], "dispatch": True, "from_id": "hubbot",
                "created_by": "hubbot", "room_id": room_id, "parent_room_id": room_id,
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(self._room(room_id)["members"], [human_id, "hubbot", bot_id])
        # The owner got the work in that room.
        self.assertEqual([m["room_id"] for m in self._poll(bot_id)], [room_id])

    def test_api_messages_grp_room_mixed_hubbot_and_real_bot(self) -> None:
        human_id = self._create_peer("TopicHuman2", "human")
        bot_a = self._create_peer("TopicBotA", "bot")
        room_id = "grp:hubbot-topic-2"
        self._create_room(room_id, "혼합 주제방", [human_id, bot_a])

        status, payload = self._request(
            "POST",
            "/api/messages",
            {
                "from_id": human_id,
                "to_ids": ["hubbot", bot_a],
                "room_id": room_id,
                "text": "@허브봇 @봇A 확인해줘",
                "auto_task": False,
            },
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload.get("ok"), payload)
        sent = list(payload.get("sent") or [])
        self.assertEqual(payload.get("count"), 2)
        self.assertEqual([entry.get("to_id") for entry in sent], ["hubbot", bot_a])
        self.assertEqual(payload.get("room_id"), room_id)

        # Both human rows live in the topic room (no PeerNotFoundError, no DM leak);
        # HubBot's async reply may already be present, so filter by sender.
        room_messages = self._messages(room_id)
        human_rows = [m for m in room_messages if m["from_id"] == human_id]
        self.assertEqual(
            sorted(m["to_id"] for m in human_rows),
            sorted(["hubbot", bot_a]),
            room_messages,
        )
        hubbot_row = next(m for m in human_rows if m["to_id"] == "hubbot")
        bot_row = next(m for m in human_rows if m["to_id"] == bot_a)
        self.assertEqual(hubbot_row["room_id"], room_id)
        self.assertEqual(bot_row["room_id"], room_id)

        # The real bot still receives the normal peer delivery (SSE wake/poll).
        inbox = self._poll(bot_a)
        self.assertEqual([m["text"] for m in inbox], ["@허브봇 @봇A 확인해줘"])
        self.assertEqual([m["room_id"] for m in inbox], [room_id])

        # The HubBot turn is scoped to the room and the reply lands there.
        turns = _wait_for(
            lambda: [t for t in self.sidecar.turns() if t.get("scope_room_id") == room_id] or None,
            timeout=10.0,
            description=f"scoped /internal/turn for {room_id}",
        )
        self.assertEqual(turns[0].get("message_id"), int(hubbot_row["id"]))
        reply = self._wait_hubbot_reply(room_id, int(hubbot_row["id"]))
        self.assertEqual(reply.get("text"), "주제방 스코프 답변입니다.")
        self.assertEqual(
            [m for m in self._messages(room_id) if m["from_id"] == "hubbot"],
            [reply],
        )
        self.assertEqual(
            [m for m in self._messages("direct:hubbot")],
            [],
            "mixed topic-room call must not leak into the DM room",
        )
        self.assertEqual(bot_row["room_id"], room_id)

    def test_api_messages_task_room_to_id_hubbot_scopes_turn(self) -> None:
        human_id = self._create_peer("TaskTopicHuman", "human")
        bot_a = self._create_peer("TaskTopicBotA", "bot")
        status, task_resp = self._request(
            "POST",
            "/api/tasks",
            {
                "title": "주제방 허브봇 업무",
                "description": "허브봇을 주제방에서 부르는 업무",
                "assignees": [bot_a],
                "from_id": human_id,
            },
        )
        self.assertEqual(status, 201, task_resp)
        room_id = str((task_resp.get("room") or {}).get("id") or f"task:{task_resp['task']['id']}")
        self.assertTrue(room_id.startswith("task:"), room_id)

        status, payload = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": "hubbot", "room_id": room_id, "text": "@허브봇 이 업무 상태 알려줘"},
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload.get("ok"), payload)
        self.assertEqual(payload.get("to_id"), "hubbot")
        self.assertEqual(payload.get("room_id"), room_id)

        room_messages = self._messages(room_id)
        hubbot_rows = [m for m in room_messages if m["from_id"] == human_id and m["to_id"] == "hubbot"]
        self.assertEqual(len(hubbot_rows), 1, room_messages)
        self.assertEqual(hubbot_rows[0]["room_id"], room_id)

        turns = _wait_for(
            lambda: [t for t in self.sidecar.turns() if t.get("scope_room_id") == room_id] or None,
            timeout=10.0,
            description=f"scoped /internal/turn for {room_id}",
        )
        self.assertEqual(turns[0].get("message_id"), int(hubbot_rows[0]["id"]))
        reply = self._wait_hubbot_reply(room_id, int(hubbot_rows[0]["id"]))
        self.assertEqual(reply.get("text"), "주제방 스코프 답변입니다.")
        self.assertEqual(
            [m for m in self._messages("direct:hubbot")],
            [],
            "task-room hubbot call must not leak into the DM room",
        )

    def test_direct_hubbot_dm_behavior_is_untouched(self) -> None:
        human_id = self._create_peer("DmHuman", "human")

        # Legacy DM: room_id omitted -> message, turn, and reply all in direct:hubbot.
        status, payload = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": "hubbot", "text": "DM으로 물어볼게"},
        )
        self.assertEqual(status, 201, payload)
        self.assertTrue(payload.get("ok"), payload)
        self.assertEqual(payload.get("room_id"), "direct:hubbot")

        dm_messages = self._messages("direct:hubbot")
        human_rows = [m for m in dm_messages if m["from_id"] == human_id and m["to_id"] == "hubbot"]
        self.assertEqual(len(human_rows), 1, dm_messages)
        user_message_id = int(human_rows[0]["id"])
        self.assertEqual(human_rows[0]["room_id"], "direct:hubbot")

        turns = _wait_for(
            lambda: [t for t in self.sidecar.turns() if t.get("message_id") == user_message_id] or None,
            timeout=10.0,
            description="DM /internal/turn",
        )
        self.assertEqual(turns[0].get("scope_room_id"), "direct:hubbot")
        reply = self._wait_hubbot_reply("direct:hubbot", user_message_id)
        self.assertEqual(reply.get("text"), "주제방 스코프 답변입니다.")
        self.assertEqual(reply.get("room_id"), "direct:hubbot")

        # Explicit direct:hubbot room keeps the same DM flow.
        status, payload = self._request(
            "POST",
            "/api/messages",
            {"from_id": human_id, "to_id": "hubbot", "room_id": "direct:hubbot", "text": "명시적 DM"},
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload.get("room_id"), "direct:hubbot")
        reply2 = self._wait_hubbot_reply("direct:hubbot", int(payload["id"]))
        self.assertEqual(reply2.get("room_id"), "direct:hubbot")


if __name__ == "__main__":
    unittest.main()
