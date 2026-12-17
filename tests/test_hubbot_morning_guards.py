"""Parity tests for Track A morning guards (TS `hubbot_engine.ts`).

Covers:
1. Recent executed outreach dedup cooldown (§1.A) including alias -> canonical peer ID
   normalization, #5616 complaint suppression, benign ping suppression, distinct
   directive allowance, explicit resend allowance, and non-blocking `handlePending`.
2. User-directed single-peer status-inquiry confirmation relaxation (§1.B) plus
   directive/mutation blocklist, mixed-round guard, and multi-bot fan-out guard.
3. Silent reply markers (§2): background watchdog suppression (#5652), false-positive
   safety on mid-sentence Korean mentions, and foreground silent-reply rewrite.
4. KST timestamp localization (§3): `formatIsoInUserTimeZone`, `formatDueAtLabel`,
   `formatBotSchedules`, `formatRoomMessages`, `formatSearchHits`, and confirmation
   previews while preserving raw ISO strings in `execution.data`.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import unittest
from typing import Any


REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINE_TS = REPO_ROOT / "hubbot_engine.ts"
SHARED_TS = REPO_ROOT / "hubbot_shared.ts"


def _run_bun_ts(script: str) -> dict[str, Any]:
    rendered = script.replace("__ENGINE_PATH__", json.dumps(str(ENGINE_TS)))
    rendered = rendered.replace("__SHARED_PATH__", json.dumps(str(SHARED_TS)))
    proc = subprocess.run(
        ["bun", "-e", rendered],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"bun script failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    if not lines:
        raise AssertionError(f"bun script produced no stdout\nSTDERR:\n{proc.stderr}")
    return json.loads(lines[-1])


class HubBotMorningGuardsTsParityTests(unittest.TestCase):
    def test_silent_reply_marker_and_watchdog_verdict(self) -> None:
        data = _run_bun_ts(
            """
            import {
              isSilentReplyMarker,
              parseWatchdogBackgroundVerdict,
            } from __SHARED_PATH__;

            const samples = {
              empty: isSilentReplyMarker(""),
              spaces: isSilentReplyMarker("   "),
              silentExact: isSilentReplyMarker("[SILENT]"),
              silentDash: isSilentReplyMarker("[SILENT] — 이미 보고됨"),
              noAlert: isSilentReplyMarker("[NO_ALERT]"),
              noReply: isSilentReplyMarker("NO_REPLY: waiting"),
              korean5652: isSilentReplyMarker("[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]"),
              koreanParen: isSilentReplyMarker("(침묵) 특이사항 없음"),
              midSentenceSafe: isSilentReplyMarker("맥대표가 아직 무응답 상태라 13시에 다시 확인하겠습니다."),
              multiParagraphSafe: isSilentReplyMarker("[무응답 요약]\\n\\n상세 보고 본문입니다."),
              verdict5652: parseWatchdogBackgroundVerdict("[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]"),
              verdictEmpty: parseWatchdogBackgroundVerdict(""),
              verdictNormal: parseWatchdogBackgroundVerdict("맥대표가 아직 무응답 상태라 13시에 다시 확인하겠습니다."),
            };
            console.log(JSON.stringify(samples));
            """
        )
        self.assertFalse(data["empty"])
        self.assertFalse(data["spaces"])
        self.assertTrue(data["silentExact"])
        self.assertTrue(data["silentDash"])
        self.assertTrue(data["noAlert"])
        self.assertTrue(data["noReply"])
        self.assertTrue(data["korean5652"])
        self.assertTrue(data["koreanParen"])
        self.assertFalse(data["midSentenceSafe"])
        self.assertFalse(data["multiParagraphSafe"])
        self.assertEqual(data["verdict5652"], {"silent": True, "text": ""})
        self.assertEqual(data["verdictEmpty"], {"silent": True, "text": ""})
        self.assertFalse(data["verdictNormal"]["silent"])
        self.assertIn("무응답 상태", data["verdictNormal"]["text"])

    def test_kst_timestamp_helpers_and_engine_formatters_preserve_raw_data(self) -> None:
        data = _run_bun_ts(
            """
            import {
              HubBotEngine,
              buildHubBotSystemPrompt,
              formatDueAtLabel,
              formatIsoInUserTimeZone,
            } from __ENGINE_PATH__;

            const iso = "2026-12-16T00:22:20Z";
            const now = Date.parse("2026-12-15T23:22:20Z");
            const kstDirect = formatIsoInUserTimeZone(iso, "Asia/Seoul");
            const utcDirect = formatIsoInUserTimeZone(iso, "UTC");
            const invalidDirect = formatIsoInUserTimeZone("not-a-date", "Asia/Seoul");
            const dueKst = formatDueAtLabel(iso, now, "Asia/Seoul");
            const dueDefaultUtc = formatDueAtLabel(iso, now);
            const prompt = buildHubBotSystemPrompt({
              fleetSummary: "에이전트 봇 1대",
              currentTime: {
                timezone: "Asia/Seoul",
                formatted: "2026-12-16 (수) 09:30 KST (UTC+09:00)",
              },
            });

            let callIndex = 0;
            const recordedToolMessages: any[] = [];
            const server = Bun.serve({
              port: 0,
              async fetch(req) {
                const body: any = await req.json();
                for (const msg of body.messages ?? []) {
                  if (msg.role === "tool") recordedToolMessages.push(msg);
                }
                callIndex += 1;
                if (callIndex === 1) {
                  return Response.json({
                    choices: [{
                      message: {
                        role: "assistant",
                        content: "",
                        tool_calls: [
                          { id: "c1", type: "function", function: { name: "list_bot_schedules", arguments: "{}" } },
                          { id: "c2", type: "function", function: { name: "read_room_messages", arguments: JSON.stringify({ room_id: "direct:openbot-mac-1" }) } },
                          { id: "c3", type: "function", function: { name: "search_messages", arguments: JSON.stringify({ query: "점검" }) } },
                        ],
                      },
                    }],
                  });
                }
                if (callIndex === 2) {
                  return Response.json({
                    choices: [{ message: { role: "assistant", content: "조회 완료했습니다." } }],
                  });
                }
                return Response.json({
                  choices: [{
                    message: {
                      role: "assistant",
                      content: "",
                      tool_calls: [{
                        id: "c4",
                        type: "function",
                        function: {
                          name: "upsert_bot_schedule",
                          arguments: JSON.stringify({
                            bot_id: "openbot-mac-1",
                            theme: "배포",
                            title: "오전 점검",
                            why: "일정 확인",
                            scheduled_at: iso,
                          }),
                        },
                      }],
                    },
                  }],
                });
              },
            });

            try {
              const host: any = {
                listPeers: () => [
                  { id: "human", name: "Owner", role: "human", status: "online" },
                  { id: "openbot-mac-1", alias: "맥대표", name: "MacRep", role: "bot", kind: "agent", status: "online" },
                ],
                listTasks: () => [],
                listPendingApprovals: () => [],
                listRecentMessages: () => [],
                listBotSchedules: () => [{
                  id: 1,
                  bot_id: "openbot-mac-1",
                  bot_name: "맥대표",
                  theme: "배포",
                  title: "오전 점검",
                  why: "일정 확인",
                  scheduled_at: iso,
                  duration_min: 30,
                  status: "pending",
                }],
                readRoomMessages: async () => ({
                  room_id: "direct:openbot-mac-1",
                  messages: [{
                    id: 10,
                    from_id: "openbot-mac-1",
                    from_name: "맥대표",
                    text: "점검 완료",
                    sent_at: iso,
                  }],
                }),
                searchMessages: () => [{
                  id: 10,
                  room_id: "direct:openbot-mac-1",
                  from_id: "openbot-mac-1",
                  from_name: "맥대표",
                  text: "점검 완료",
                  sent_at: iso,
                }],
              };
              const engine = new HubBotEngine(host);
              const config: any = {
                provider: "openai",
                auth_type: "api_key",
                model: "test-model",
                base_url: `http://127.0.0.1:${server.port}/v1`,
                api_key: "test-key",
                confirm_before_action: true,
                user_timezone: "Asia/Seoul",
                decision_mode: "off",
              };
              await engine.handleMessage({ sender_id: "human", text: "일정과 메시지 확인해줘", config, mode: "autonomous" });
              const staged = await engine.handleMessage({ sender_id: "human", text: "일정 등록해줘", config, mode: "autonomous" });
              const payloads = Object.fromEntries(
                recordedToolMessages.map((msg) => [msg.tool_call_id || msg.name, JSON.parse(msg.content)])
              );
              console.log(JSON.stringify({
                kstDirect,
                utcDirect,
                invalidDirect,
                dueKst,
                dueDefaultUtc,
                promptHasNoDoubleShift: prompt.includes("시간대 변환을 다시 적용하지 마세요"),
                scheduleMessage: payloads.c1.message,
                scheduleRawIso: payloads.c1.data.schedules[0].scheduled_at,
                roomMessage: payloads.c2.message,
                roomRawIso: payloads.c2.data.messages[0].sent_at,
                searchMessage: payloads.c3.message,
                searchRawIso: payloads.c3.data.hits[0].sent_at,
                stagedPreview: staged.text,
              }));
            } finally {
              server.stop(true);
            }
            """
        )
        self.assertEqual(data["kstDirect"], "2026-12-16 09:22 KST")
        self.assertEqual(data["utcDirect"], "2026-12-16 00:22 UTC")
        self.assertEqual(data["invalidDirect"], "not-a-date")
        self.assertTrue(data["dueKst"].startswith("2026-12-16 09:22 KST ("))
        self.assertNotIn("UTC", data["dueKst"])
        self.assertTrue(data["dueDefaultUtc"].startswith("2026-12-16 00:22 UTC ("))
        self.assertTrue(data["promptHasNoDoubleShift"])
        self.assertIn("2026-12-16 09:22 KST", data["scheduleMessage"])
        self.assertEqual(data["scheduleRawIso"], "2026-12-16T00:22:20Z")
        self.assertIn("2026-12-16 09:22 KST", data["roomMessage"])
        self.assertEqual(data["roomRawIso"], "2026-12-16T00:22:20Z")
        self.assertIn("2026-12-16 09:22 KST", data["searchMessage"])
        self.assertEqual(data["searchRawIso"], "2026-12-16T00:22:20Z")
        self.assertIn("2026-12-16 09:22 KST", data["stagedPreview"])

    def test_foreground_silent_rewrite_inquiry_relaxation_and_outreach_dedup(self) -> None:
        data = _run_bun_ts(
            """
            import {
              HUBBOT_FOREGROUND_SILENT_REPLY_FALLBACK,
              HUBBOT_TOOLS,
              HubBotEngine,
              actionFromToolCallForTest,
              buildHubBotSystemPrompt,
              coalesceHubBotToolActions,
              evaluateHubBotAction,
              formatAskBotStatusWireText,
              userRequestsOutreachResend,
            } from __ENGINE_PATH__;

            const topic = "Shipmas";
            const question = "현재 진행 상태와 막힌 점을 알려주세요";
            const internalBot = (id: string, alias = "") => ({
              id,
              ...(alias ? { alias } : {}),
              name: alias || id,
              role: "bot",
              kind: "agent",
              status: "online",
              active_tasks: 0,
              unanswered_count: 0,
            });
            const fiveIds = ["bot-five-1", "bot-five-2", "bot-five-3", "bot-five-4", "bot-five-5"];
            const sixIds = ["bot-six-1", "bot-six-2", "bot-six-3", "bot-six-4", "bot-six-5", "bot-six-6"];
            const crossIds = ["bot-cross-1", "bot-cross-2", "bot-cross-3", "bot-cross-4", "bot-cross-5", "bot-cross-6"];
            const peers: any[] = [
              { id: "human", name: "Owner", role: "human", status: "online", active_tasks: 0, unanswered_count: 0 },
              { id: "host-1", name: "OpenBot Host", kind: "openbot-host", status: "online", active_tasks: 0, unanswered_count: 0 },
              internalBot("bot-single"),
              ...fiveIds.map((id, index) => internalBot(id, index === 0 ? "오봇1" : "")),
              ...sixIds.map((id) => internalBot(id)),
              ...crossIds.map((id) => internalBot(id)),
              internalBot("bot-dupe", "듀프봇"),
              internalBot("bot-mixed-ask"),
              internalBot("bot-mixed-send"),
              internalBot("bot-schedule"),
              internalBot("bot-crossdup"),
              { ...internalBot("bot-ext"), external: true },
              { ...internalBot("bot-ext-is"), is_external: true },
              { ...internalBot("bot-ext-kind"), kind: "external" },
              { ...internalBot("bot-ext-role"), role: "external" },
              { ...internalBot("bot-ext-category"), peer_category: "external" },
            ];

            const askCall = (id: string, botId: string, askTopic = topic, askQuestion = question) => ({
              id,
              name: "ask_bot_status",
              args: { bot_id: botId, topic: askTopic, question: askQuestion },
            });
            const askRound = (prefix: string, botIds: string[]) => ({
              tool_calls: botIds.map((botId, index) => askCall(`${prefix}${index + 1}`, botId)),
            });
            const queue: Array<any> = [
              // 1) Foreground silent marker rewrite (#5652)
              { content: "[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]" },
              // 2) Even a benign-looking free-text send_message_to_bot always stages now.
              { tool_calls: [{ id: "send1", name: "send_message_to_bot", args: { bot_id: "bot-single", text: "현재 진행 상황 확인 부탁드립니다" } }] },
              // 3) One structural ask_bot_status executes without a confirmation card.
              { tool_calls: [askCall("single1", "bot-single")] },
              { content: "한 대 상태 확인을 보냈습니다." },
              // 4) Five distinct internal agent bots execute in one pure inquiry round.
              { tool_calls: [
                askCall("five1", "오봇1"),
                ...fiveIds.slice(1).map((botId, index) => askCall(`five${index + 2}`, botId)),
              ] },
              { content: "다섯 대 상태 확인을 보냈습니다." },
              // 5) Six distinct bots exceed the same-turn cap, so the whole batch stages.
              askRound("six", sixIds),
              // After confirmation those six execute and are recorded for dedup.
              // 6) Repeating one confirmed inquiry is suppressed by recent-outreach dedup.
              { tool_calls: [askCall("repeat1", "bot-six-1")] },
              { content: "방금 확인 요청을 이미 보냈습니다." },
              // 7) Four direct asks followed by two more in the same user turn exceed 5 total.
              askRound("crossA", crossIds.slice(0, 4)),
              askRound("crossB", crossIds.slice(4)),
              // 8) Canonical-id + alias duplicates in one batch are not direct-executed.
              { tool_calls: [
                askCall("dupe1", "bot-dupe"),
                askCall("dupe2", "듀프봇"),
              ] },
              // 9) Mixing an inquiry with a mutating directive stages both actions.
              { tool_calls: [
                askCall("mixed1", "bot-mixed-ask"),
                { id: "mixed2", name: "send_message_to_bot", args: { bot_id: "bot-mixed-send", text: "새 로그를 수집해줘" } },
              ] },
              // 10) Explicit external, human, host and unknown targets are denied.
              { tool_calls: ["bot-ext", "human", "host-1", "ghost-bot"].map((botId, index) => askCall(`invalid${index + 1}`, botId)) },
              { content: "대상을 확인해 주세요." },
              // 11) A referenced already-closed schedule is skipped without any status-marker guessing.
              { tool_calls: [askCall("schedule1", "bot-schedule", "일정 #68", "완료 여부만 알려주세요")] },
              { content: "완료된 일정은 다시 확인하지 않습니다." },
              // 12) A canonical-peer duplicate in a later round of the SAME user turn also stages.
              askRound("crossdupA", ["bot-crossdup"]),
              askRound("crossdupB", ["bot-crossdup"]),
            ];

            const sent: Array<{ bot_id: string; text: string }> = [];
            const capturedToolContents: string[] = [];
            const scheduleLookups: any[] = [];
            const server = Bun.serve({
              port: 0,
              async fetch(req) {
                const body: any = await req.json();
                for (const msg of body.messages ?? []) {
                  if (msg.role === "tool" && typeof msg.content === "string") {
                    capturedToolContents.push(msg.content);
                  }
                }
                const next = queue.shift() ?? { content: "완료" };
                if (next.tool_calls) {
                  return Response.json({
                    choices: [{
                      message: {
                        role: "assistant",
                        content: "",
                        tool_calls: next.tool_calls.map((tc: any) => ({
                          id: tc.id,
                          type: "function",
                          function: { name: tc.name, arguments: JSON.stringify(tc.args) },
                        })),
                      },
                    }],
                  });
                }
                return Response.json({
                  choices: [{ message: { role: "assistant", content: next.content } }],
                });
              },
            });

            try {
              const host: any = {
                listPeers: () => peers,
                listTasks: () => [{ id: 7, title: "배포 점검", status: "queued", assignees: ["bot-mixed-send"] }],
                listPendingApprovals: () => [],
                listRecentMessages: () => [],
                listBotSchedules: (input: any) => {
                  scheduleLookups.push(input);
                  return input?.bot_id === "bot-schedule"
                    ? [{ id: 68, bot_id: "bot-schedule", title: "완료된 일정", status: "done" }]
                    : [];
                },
                sendMessageToBot: async ({ bot_id, text }: any) => {
                  sent.push({ bot_id, text });
                  return { ok: true, message: `${bot_id}에게 발송 완료` };
                },
                updateTask: async () => ({ ok: true, message: "업무 수정 완료" }),
              };
              const gateHost: any = { listPeers: () => peers, listTasks: () => [] };
              const askTool = HUBBOT_TOOLS.find((tool: any) => tool.name === "ask_bot_status");
              const parsedAsk = actionFromToolCallForTest(
                "ask_bot_status",
                JSON.stringify({ bot_id: "bot-single", topic, question }),
              );
              const gateFor = (botId: string, overrides: any = {}) => evaluateHubBotAction(
                { type: "ask_bot_status", bot_id: botId, topic, question, ...overrides },
                true,
                true,
                gateHost,
              );
              const coalescedAsks = coalesceHubBotToolActions([
                { type: "ask_bot_status", bot_id: "bot-single", topic, question },
                { type: "ask_bot_status", bot_id: "bot-five-2", topic, question },
              ] as any);
              const prompt = buildHubBotSystemPrompt({ fleetSummary: "에이전트 봇 2대 · 서버·호스트 1대" });
              const newline = String.fromCharCode(10);
              const expectedWire = `[상태 확인 요청 · ${topic}]${newline}${question}${newline}(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)`;
              const helperChecks = {
                schemaRequired: askTool?.parameters?.required ?? [],
                schemaAdditionalProperties: askTool?.parameters?.additionalProperties,
                parsedAsk,
                parsedEmptyAsk: actionFromToolCallForTest(
                  "ask_bot_status",
                  JSON.stringify({ bot_id: "bot-single", topic: " ", question }),
                ),
                validStage: evaluateHubBotAction(parsedAsk, true, false, gateHost),
                validDirect: evaluateHubBotAction(parsedAsk, true, true, gateHost),
                emptyTopicDenied: evaluateHubBotAction(
                  { type: "ask_bot_status", bot_id: "bot-single", topic: " ", question },
                  true,
                  true,
                  gateHost,
                ),
                externalBoolDenied: gateFor("bot-ext"),
                externalIsDenied: gateFor("bot-ext-is"),
                externalKindDenied: gateFor("bot-ext-kind"),
                externalRoleDenied: gateFor("bot-ext-role"),
                externalCategoryDenied: gateFor("bot-ext-category"),
                humanDenied: gateFor("human"),
                hostDenied: gateFor("host-1"),
                unknownDenied: gateFor("ghost-bot"),
                benignSendStillStages: evaluateHubBotAction(
                  { type: "send_message_to_bot", bot_id: "bot-single", text: "현재 진행 상황 확인 부탁드립니다" },
                  true,
                  false,
                  gateHost,
                ),
                coalesceTypes: coalescedAsks.map((action: any) => action.type),
                coalesceCount: coalescedAsks.length,
                exportedWire: formatAskBotStatusWireText(` ${topic} `, ` ${question} `),
                expectedWire,
                promptHasAskGuidance: prompt.includes("ask_bot_status(bot_id, topic, question)"),
                promptHasSendGuidance: prompt.includes("send_message_to_bot(bot_id, text)"),
                promptHasCap: prompt.includes("1~5대"),
                promptHasCeoLiteral: prompt.includes("CEO"),
                resendDetected: userRequestsOutreachResend("다시 보내줘"),
              };

              const engine = new HubBotEngine(host);
              const config: any = {
                provider: "openai",
                auth_type: "api_key",
                model: "test-model",
                base_url: `http://127.0.0.1:${server.port}/v1`,
                api_key: "test-key",
                confirm_before_action: true,
                user_timezone: "Asia/Seoul",
                decision_mode: "off",
              };
              const turn = (text: string) => engine.handleMessage({ sender_id: "human", text, config, mode: "autonomous" });

              const r1 = await turn("진행 상황 어때?");

              const r2SendStage = await turn("해커톤한테 상태 확인해봐");
              const sentAfterSendStage = sent.length;
              await turn("취소");

              const r3Single = await turn("봇 상태 확인해줘");
              const sentAfterSingle = sent.length;

              const r4Five = await turn("다섯 봇 상태를 확인해줘");
              const sentAfterFive = sent.length;
              const fiveTargets = sent.slice(1, 6).map((entry) => entry.bot_id);

              const r5SixStage = await turn("여섯 봇 상태를 확인해줘");
              const sentAfterSixStage = sent.length;
              const r5SixConfirm = await turn("확인");
              const sentAfterSixConfirm = sent.length;

              const r6Repeat = await turn("같은 상태를 확인해줘");
              const sentAfterRepeat = sent.length;

              const sentBeforeCross = sent.length;
              const r7Cross = await turn("남은 봇 상태를 확인해줘");
              const sentAfterCross = sent.length;
              const crossExecutedTargets = sent.slice(sentBeforeCross).map((entry) => entry.bot_id);
              await turn("취소");

              const r8Dupe = await turn("같은 봇을 두 번 확인해줘");
              const sentAfterDupe = sent.length;
              await turn("취소");

              const r9Mixed = await turn("상태 확인과 작업 지시를 함께 해줘");
              const sentAfterMixed = sent.length;
              await turn("취소");

              const r10Invalid = await turn("외부와 잘못된 대상 상태를 확인해줘");
              const sentAfterInvalid = sent.length;

              const r11ClosedSchedule = await turn("완료된 일정 상태를 확인해줘");
              const sentAfterClosedSchedule = sent.length;

              const sentBeforeCrossDup = sent.length;
              const r12CrossDup = await turn("같은 봇 상태를 이어서 확인해줘");
              const sentAfterCrossDup = sent.length;
              const crossDupExecutedTargets = sent.slice(sentBeforeCrossDup).map((entry) => entry.bot_id);
              await turn("취소");

              console.log(JSON.stringify({
                helperChecks,
                fallbackConst: HUBBOT_FOREGROUND_SILENT_REPLY_FALLBACK,
                r1Text: r1.text,
                r2SendStaged: Boolean(r2SendStage.staged),
                r2Preview: r2SendStage.text,
                sentAfterSendStage,
                r3SingleStaged: Boolean(r3Single.staged),
                sentAfterSingle,
                singleSent: sent[0] ?? null,
                r4FiveStaged: Boolean(r4Five.staged),
                sentAfterFive,
                fiveTargets,
                r5SixStaged: Boolean(r5SixStage.staged),
                r5SixPreview: r5SixStage.text,
                sentAfterSixStage,
                r5SixConfirmText: r5SixConfirm.text,
                sentAfterSixConfirm,
                r6RepeatStaged: Boolean(r6Repeat.staged),
                sentAfterRepeat,
                hasAlreadySentRecently: capturedToolContents.some((content) => content.includes('"already_sent_recently":true')),
                previousWasStatusInquiry: capturedToolContents.some((content) => content.includes('"previous_was_status_inquiry":true')),
                r7CrossStaged: Boolean(r7Cross.staged),
                sentAfterCross,
                crossExecutedTargets,
                r8DupeStaged: Boolean(r8Dupe.staged),
                sentAfterDupe,
                r9MixedStaged: Boolean(r9Mixed.staged),
                sentAfterMixed,
                r10InvalidStaged: Boolean(r10Invalid.staged),
                sentAfterInvalid,
                externalDenied: capturedToolContents.some((content) => content.includes("외부 피어에게는 ask_bot_status")),
                humanDenied: capturedToolContents.some((content) => content.includes("사람에게는 ask_bot_status")),
                hostDenied: capturedToolContents.some((content) => content.includes("서버·호스트 실행 환경은 상태 확인 대상이 아닙니다")),
                unknownDenied: capturedToolContents.some((content) => content.includes("상태 확인 대상 봇을 찾을 수 없습니다")),
                r11ClosedScheduleStaged: Boolean(r11ClosedSchedule.staged),
                sentAfterClosedSchedule,
                scheduleLookupCount: scheduleLookups.length,
                scheduleLookupBotId: scheduleLookups[0]?.bot_id ?? "",
                closedScheduleSkipped: capturedToolContents.some((content) => content.includes('"reason":"referenced_schedules_closed"')),
                r12CrossDupStaged: Boolean(r12CrossDup.staged),
                sentAfterCrossDup,
                crossDupExecutedTargets,
                sent,
              }));
            } finally {
              server.stop(true);
            }
            """
        )

        helpers = data["helperChecks"]
        self.assertEqual(helpers["schemaRequired"], ["bot_id", "topic", "question"])
        self.assertIs(helpers["schemaAdditionalProperties"], False)
        self.assertEqual(
            helpers["parsedAsk"],
            {"type": "ask_bot_status", "bot_id": "bot-single", "topic": "Shipmas", "question": "현재 진행 상태와 막힌 점을 알려주세요"},
        )
        self.assertIsNone(helpers["parsedEmptyAsk"])
        self.assertEqual(helpers["validStage"], "require_confirmation")
        self.assertEqual(helpers["validDirect"], "allow")
        self.assertEqual(helpers["emptyTopicDenied"], "deny")
        self.assertEqual(helpers["externalBoolDenied"], "deny")
        self.assertEqual(helpers["externalIsDenied"], "deny")
        self.assertEqual(helpers["externalKindDenied"], "deny")
        self.assertEqual(helpers["externalRoleDenied"], "deny")
        self.assertEqual(helpers["externalCategoryDenied"], "deny")
        self.assertEqual(helpers["humanDenied"], "deny")
        self.assertEqual(helpers["hostDenied"], "deny")
        self.assertEqual(helpers["unknownDenied"], "deny")
        self.assertEqual(helpers["benignSendStillStages"], "require_confirmation")
        self.assertEqual(helpers["coalesceTypes"], ["ask_bot_status", "ask_bot_status"])
        self.assertEqual(helpers["coalesceCount"], 2)
        expected_wire = "[상태 확인 요청 · Shipmas]\n현재 진행 상태와 막힌 점을 알려주세요\n(현황·진행 상태 회신 전용 — 신규 작업 실행 금지)"
        self.assertEqual(helpers["exportedWire"], expected_wire)
        self.assertEqual(helpers["expectedWire"], expected_wire)
        self.assertTrue(helpers["promptHasAskGuidance"])
        self.assertTrue(helpers["promptHasSendGuidance"])
        self.assertTrue(helpers["promptHasCap"])
        self.assertFalse(helpers["promptHasCeoLiteral"])
        self.assertTrue(helpers["resendDetected"])

        self.assertEqual(data["r1Text"], data["fallbackConst"])
        self.assertTrue(data["r2SendStaged"])
        self.assertIn("실행 전 확인", data["r2Preview"])
        self.assertEqual(data["sentAfterSendStage"], 0)

        self.assertFalse(data["r3SingleStaged"])
        self.assertEqual(data["sentAfterSingle"], 1)
        self.assertEqual(data["singleSent"]["bot_id"], "bot-single")
        self.assertEqual(data["singleSent"]["text"], expected_wire)

        self.assertFalse(data["r4FiveStaged"])
        self.assertEqual(data["sentAfterFive"], 6)
        self.assertEqual(
            data["fiveTargets"],
            ["bot-five-1", "bot-five-2", "bot-five-3", "bot-five-4", "bot-five-5"],
        )

        self.assertTrue(data["r5SixStaged"])
        self.assertIn("실행 전 확인", data["r5SixPreview"])
        self.assertEqual(data["sentAfterSixStage"], 6)
        self.assertIn("실행했습니다", data["r5SixConfirmText"])
        self.assertEqual(data["sentAfterSixConfirm"], 12)

        self.assertFalse(data["r6RepeatStaged"])
        self.assertEqual(data["sentAfterRepeat"], 12)
        self.assertTrue(data["hasAlreadySentRecently"])
        self.assertTrue(data["previousWasStatusInquiry"])

        self.assertTrue(data["r7CrossStaged"])
        self.assertEqual(data["sentAfterCross"], 16)
        self.assertEqual(data["crossExecutedTargets"], ["bot-cross-1", "bot-cross-2", "bot-cross-3", "bot-cross-4"])

        self.assertTrue(data["r8DupeStaged"])
        self.assertEqual(data["sentAfterDupe"], 16)
        self.assertTrue(data["r9MixedStaged"])
        self.assertEqual(data["sentAfterMixed"], 16)

        self.assertFalse(data["r10InvalidStaged"])
        self.assertEqual(data["sentAfterInvalid"], 16)
        self.assertTrue(data["externalDenied"])
        self.assertTrue(data["humanDenied"])
        self.assertTrue(data["hostDenied"])
        self.assertTrue(data["unknownDenied"])
        self.assertFalse(data["r11ClosedScheduleStaged"])
        self.assertEqual(data["sentAfterClosedSchedule"], 16)
        self.assertEqual(data["scheduleLookupCount"], 1)
        self.assertEqual(data["scheduleLookupBotId"], "bot-schedule")
        self.assertTrue(data["closedScheduleSkipped"])
        self.assertTrue(data["r12CrossDupStaged"])
        self.assertEqual(data["sentAfterCrossDup"], 17)
        self.assertEqual(data["crossDupExecutedTargets"], ["bot-crossdup"])
        self.assertTrue(all(entry["text"].startswith("[상태 확인 요청 · ") for entry in data["sent"]))


if __name__ == "__main__":
    unittest.main()
