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


def _run_bun_ts(script: str) -> dict[str, Any]:
    rendered = script.replace("__ENGINE_PATH__", json.dumps(str(ENGINE_TS)))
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
            } from __ENGINE_PATH__;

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
              HubBotEngine,
              isUserDirectedStatusInquiry,
              userRequestsOutreachResend,
            } from __ENGINE_PATH__;

            const liveUser = "아이씨. 뭔소리야. 헤커톤 한테 다시 물어봐.";
            const liveOutbound = "[허브봇 → 해커톤] CEO가 Shipmas 마감(12/20 16:59 KST) 기준으로 다시 확인을 요청했습니다. 2) 12/20 16:59 마감을 지킬 수 있는 대안 경로가 실제로 있는지, 있으면 지금 착수 가능한 것과 CEO 결정(카드·결제 등)이 필요한 것을 구분해 주세요.";
            const helperChecks = {
              inquiryOk: isUserDirectedStatusInquiry("해커톤한테 상태 확인해봐", "현재 해커톤 진행 상황 확인 부탁드립니다"),
              liveRegression: isUserDirectedStatusInquiry(liveUser, liveOutbound),
              resendDetected: userRequestsOutreachResend(liveUser),
              approvalInquiry: isUserDirectedStatusInquiry("해커톤한테 Nebius 승인 도착 여부 확인해봐", "승인 도착 여부와 중단 사유를 알려주세요"),
              imperativePhrasesBlocked: ["물어보고 바로 결제하라고 해", "바로 카드 결제하세요", "카드 결제 부탁드립니다", "즉시 삭제하세요"]
                .every((text) => !isUserDirectedStatusInquiry("해커톤한테 상태 확인해봐", text)),
              asciiBoundary: ["deploy needed hotfix", "pay needed invoice", "deploy check-service", "kill status-worker"]
                .every((text) => !isUserDirectedStatusInquiry(`${text} 확인해봐`, `${text} 확인해봐`)) &&
                ["deploy status?", "deploy check"].every((text) =>
                  isUserDirectedStatusInquiry(`${text} 확인해봐`, `${text} 확인해봐`)),
              approvalNounAllowed: isUserDirectedStatusInquiry("승인 도착 여부 확인 부탁드립니다", "승인 도착 여부 확인 부탁드립니다"),
              paymentCommandBlocked: !isUserDirectedStatusInquiry("해커톤한테 Token Factory 카드 결제해줘", "카드 결제해줘"),
              deployCommandBlocked: !isUserDirectedStatusInquiry("해커톤한테 바로 배포해줘", "바로 배포해줘"),
              directiveBlocked: !isUserDirectedStatusInquiry("해커톤한테 진행 지시 보내줘", "진행 지시 보내줘"),
              skillWordSafe: isUserDirectedStatusInquiry("해커톤한테 skill 상태 확인해봐", "skill 상태 알려주세요"),
              directiveUserBlocked: isUserDirectedStatusInquiry("deveco 확인하고 맥대표에게 진행 지시 보내줘", "deveco 진행 상황을 확인해줘"),
              directiveOutboundBlocked: isUserDirectedStatusInquiry("해커톤한테 상태 확인해봐", "지금 바로 코드 수정하고 커밋해줘"),
              complaintBlocked: isUserDirectedStatusInquiry("이런것도 승인이 필요해?", "진행 상황 확인 부탁드립니다"),
            };

            const sent: Array<{ bot_id: string; text: string }> = [];
            const capturedToolContents: string[] = [];
            const queue: Array<any> = [
              // 1) Foreground silent marker rewrite (#5652)
              { content: "[무응답 — 맥대표에게 제가 보낸 확인 요청에 대한 회신 대기 중]" },
              // 2) Single-peer user-directed status inquiry -> direct execution without popup
              { tool_calls: [{ id: "t1", name: "send_message_to_bot", args: { bot_id: "bot-hack", text: liveOutbound } }] },
              { content: "해커톤 봇에 상태 확인을 요청했습니다." },
              // 3) Directive turn -> MUST stage
              { tool_calls: [{ id: "t2", name: "send_message_to_bot", args: { bot_id: "openbot-mac-1", text: "배포 실행해줘" } }] },
              // 4) Mixed round (send_message_to_bot + update_task) -> MUST stage
              { tool_calls: [
                { id: "t3", name: "send_message_to_bot", args: { bot_id: "bot-hack", text: "상태 확인" } },
                { id: "t4", name: "update_task", args: { task_id: 7, status: "in_progress" } },
              ] },
              // 5) Multi-bot fan-out (2 distinct texts) -> MUST stage
              { tool_calls: [
                { id: "t5", name: "send_message_to_bot", args: { bot_id: "openbot-mac-1", text: "상태 확인 A" } },
                { id: "t6", name: "send_message_to_bot", args: { bot_id: "bot-hack", text: "상태 확인 B" } },
              ] },
              // 6) Stage send to alias "맥대표" (will be confirmed via handlePending -> records canonical ID)
              { tool_calls: [{ id: "t7", name: "send_message_to_bot", args: { bot_id: "openbot-mac-1", text: "릴리스 노트 정리해줘" } }] },
              // 7) #5616 complaint turn: LLM tries to send using alias "맥대표" -> canonicalizes to "openbot-mac-1" -> SUPPRESSED by dedup
              { tool_calls: [{ id: "t8", name: "send_message_to_bot", args: { bot_id: "맥대표", text: "릴리스 노트 정리해줘" } }] },
              { content: "방금 발송 완료되어 회신을 대기 중입니다." },
              // 8) Distinct explicit directive within 5 min -> NOT suppressed -> stages -> confirm executes!
              { tool_calls: [{ id: "t9", name: "send_message_to_bot", args: { bot_id: "openbot-mac-1", text: "CEO 지시입니다. 카드 결제하세요. 완료 후 알려주세요." } }] },
              // 9) Explicit resend within 5 min -> NOT suppressed -> executes directly if inquiry!
              { tool_calls: [{ id: "t10", name: "send_message_to_bot", args: { bot_id: "bot-hack", text: "진행 상황 다시 확인 부탁드립니다" } }] },
              { content: "다시 확인 메시지를 보냈습니다." },
            ];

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
                listPeers: () => [
                  { id: "human", name: "Owner", role: "human", status: "online" },
                  { id: "openbot-mac-1", alias: "맥대표", name: "MacRep", role: "bot", kind: "agent", status: "online" },
                  { id: "bot-hack", alias: "해커톤", name: "HackBot", role: "bot", kind: "agent", status: "online" },
                ],
                listTasks: () => [{ id: 7, title: "배포 점검", status: "queued", assignees: ["bot-hack"] }],
                listPendingApprovals: () => [],
                listRecentMessages: () => [],
                sendMessageToBot: async ({ bot_id, text }: any) => {
                  sent.push({ bot_id, text });
                  return { ok: true, message: `${bot_id}에게 발송 완료` };
                },
                updateTask: async () => ({ ok: true, message: "업무 수정 완료" }),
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

              const r1 = await engine.handleMessage({ sender_id: "human", text: "진행 상황 어때?", config, mode: "autonomous" });
              const r2 = await engine.handleMessage({ sender_id: "human", text: liveUser, config, mode: "autonomous" });
              const sentAfterInquiry = sent.length;

              const r3 = await engine.handleMessage({ sender_id: "human", text: "맥대표한테 배포 실행하라고 전해줘", config, mode: "autonomous" });
              await engine.handleMessage({ sender_id: "human", text: "취소", config, mode: "autonomous" });

              const r4 = await engine.handleMessage({ sender_id: "human", text: "해커톤한테 상태 확인해봐", config, mode: "autonomous" });
              await engine.handleMessage({ sender_id: "human", text: "취소", config, mode: "autonomous" });

              const r5 = await engine.handleMessage({ sender_id: "human", text: "두 봇 상태 확인해봐", config, mode: "autonomous" });
              await engine.handleMessage({ sender_id: "human", text: "취소", config, mode: "autonomous" });

              const r6Stage = await engine.handleMessage({ sender_id: "human", text: "맥대표한테 릴리스 노트 정리해달라고 보내줘", config, mode: "autonomous" });
              const r6Confirm = await engine.handleMessage({ sender_id: "human", text: "확인", config, mode: "autonomous" });
              const sentAfterConfirm = sent.length;

              const r7Complaint = await engine.handleMessage({ sender_id: "human", text: "이런것도 승인이 필요해?", config, mode: "autonomous" });
              const sentAfterComplaint = sent.length;

              const r8Distinct = await engine.handleMessage({ sender_id: "human", text: "해커톤한테 바로 카드 결제하라고 전해줘", config, mode: "autonomous" });
              const r8Confirm = await engine.handleMessage({ sender_id: "human", text: "확인", config, mode: "autonomous" });
              const sentAfterDistinctConfirm = sent.length;

              const r9Resend = await engine.handleMessage({ sender_id: "human", text: "해커톤한테 상태 다시 보내줘 확인해봐", config, mode: "autonomous" });
              const sentAfterResend = sent.length;

              console.log(JSON.stringify({
                helperChecks,
                fallbackConst: HUBBOT_FOREGROUND_SILENT_REPLY_FALLBACK,
                r1Text: r1.text,
                r2Staged: Boolean(r2.staged),
                sentAfterInquiry,
                r3Staged: Boolean(r3.staged),
                r4Staged: Boolean(r4.staged),
                r5Staged: Boolean(r5.staged),
                r6Staged: Boolean(r6Stage.staged),
                r6ConfirmText: r6Confirm.text,
                sentAfterConfirm,
                r7Staged: Boolean(r7Complaint.staged),
                sentAfterComplaint,
                hasAlreadySentRecently: capturedToolContents.some((c) => c.includes('"already_sent_recently":true')),
                r8Staged: Boolean(r8Distinct.staged),
                r8ConfirmText: r8Confirm.text,
                sentAfterDistinctConfirm,
                r9Staged: Boolean(r9Resend.staged),
                sentAfterResend,
              }));
            } finally {
              server.stop(true);
            }
            """
        )
        self.assertTrue(data["helperChecks"]["inquiryOk"])
        self.assertTrue(data["helperChecks"]["liveRegression"])
        self.assertTrue(data["helperChecks"]["resendDetected"])
        self.assertTrue(data["helperChecks"]["approvalInquiry"])
        self.assertTrue(data["helperChecks"]["imperativePhrasesBlocked"])
        self.assertTrue(data["helperChecks"]["asciiBoundary"])
        self.assertTrue(data["helperChecks"]["approvalNounAllowed"])
        self.assertTrue(data["helperChecks"]["paymentCommandBlocked"])
        self.assertTrue(data["helperChecks"]["deployCommandBlocked"])
        self.assertTrue(data["helperChecks"]["directiveBlocked"])
        self.assertTrue(data["helperChecks"]["skillWordSafe"])
        self.assertFalse(data["helperChecks"]["directiveUserBlocked"])
        self.assertFalse(data["helperChecks"]["directiveOutboundBlocked"])
        self.assertFalse(data["helperChecks"]["complaintBlocked"])

        self.assertEqual(data["r1Text"], data["fallbackConst"])
        self.assertFalse(data["r2Staged"])
        self.assertEqual(data["sentAfterInquiry"], 1)
        self.assertTrue(data["r3Staged"])
        self.assertTrue(data["r4Staged"])
        self.assertTrue(data["r5Staged"])
        self.assertTrue(data["r6Staged"])
        self.assertIn("실행했습니다", data["r6ConfirmText"])
        self.assertEqual(data["sentAfterConfirm"], 2)
        self.assertFalse(data["r7Staged"])
        self.assertEqual(data["sentAfterComplaint"], 2)
        self.assertTrue(data["hasAlreadySentRecently"])
        self.assertTrue(data["r8Staged"])
        self.assertIn("실행했습니다", data["r8ConfirmText"])
        self.assertEqual(data["sentAfterDistinctConfirm"], 3)
        self.assertFalse(data["r9Staged"])
        self.assertEqual(data["sentAfterResend"], 4)


if __name__ == "__main__":
    unittest.main()
