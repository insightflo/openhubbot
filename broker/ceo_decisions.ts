// SSOT CEO Decision Workspace backend (Issue #500).
//
// Exposes read-only, full-context decision queue & detail queries plus
// confirmation-gated, CAS/idempotency-fenced actions across all decision
// sources (person_questions, human_approvals, org_review_cases,
// hub_open_incidents, task_review, business_review, bot_degraded).
//
// Key invariants:
//   1. Reading the queue or opening any item detail is 100% read-only (zero DB writes).
//   2. NEVER fabricates options, recommendations, or cost/impact numbers; missing
//      fields are surfaced explicitly so the CEO can request bot clarification.
//   3. NEVER hardcodes latest `direct:<bot>` DM fallback when no exact anchor
//      exists; returns exact `room_id + message_id` + surrounding messages
//      (preserving `question_id` on shared briefings) or honest `status: "none"`.
//   4. Approvals continue to use the official `POST /api/approvals/:id/decide`
//      contract; `person_questions` answers/defers/clarifications write to SSOT
//      inside an immediate transaction with `confirm: true`, revision/state CAS,
//      and `idempotency_key` deduplication.

import { createHash } from "node:crypto";
import type { Database } from "bun:sqlite";

export type DecisionSourceKind =
  | "approval"
  | "person_question"
  | "org_case"
  | "incident"
  | "bot_degraded"
  | "task_review"
  | "business_review";

export interface DecisionContextMessage {
  id: number;
  room_id: string | null;
  from_id: string;
  from_alias: string | null;
  text: string;
  sent_at: string;
  is_anchor: boolean;
}

export interface DecisionSourceAnchor {
  status: "exact_message" | "exact_room" | "none";
  room_id: string | null;
  message_id: number | null;
  sent_at: string | null;
  shared_briefing: boolean;
  shared_question_ids: number[];
  question_id: number | null;
  context_messages: DecisionContextMessage[];
  reason: string | null;
  can_request_bot_clarification: boolean;
  target_bot_id: string | null;
}

export interface CeoDecisionsDeps {
  db: Database;
  hubId: string;
  hubBotId: string;
  peerLabel: (peerId: string) => string;
  isValidBot: (peerId: string) => boolean;
  sendClarificationMessage: (input: {
    targetBotId: string;
    text: string;
    roomId?: string | null;
  }) => { ok: boolean; message_id?: number; room_id?: string | null; error?: string };
  notifyBotDecision: (botId: string, text: string) => void;
  cancelCard?: (approvalId: number, reason: string) => void;
  clearBriefingByKey?: (key: string) => void;
  clearLedgerMark?: (ledgerId: number, outcome: string) => void;
  onStateChanged?: () => void;
  now?: () => Date;
}

interface PersonQuestionFullRow {
  id: number;
  hub_id: string;
  key: string;
  source: string;
  bot_id: string;
  task_id: number | null;
  state: string;
  title: string;
  question: string;
  situation: string;
  raised: string;
  options_json: string;
  recommend: string;
  reason: string;
  due_at: string;
  minor: number;
  card: number;
  approval_id: number | null;
  own_card: number;
  shown_count: number;
  last_shown_at: string;
  shown_message_id: number | null;
  next_at: string;
  outcome: string;
  created_at: string;
  closed_at: string;
  follows: number | null;
  source_room_id?: string | null;
  source_message_id?: number | null;
}

interface ApprovalFullRow {
  id: number;
  requester_id: string;
  requester_alias: string | null;
  source_room_id: string | null;
  source_message_id: number | null;
  relay_message_id: number | null;
  title: string;
  summary: string;
  status: string;
  options_json: string | null;
  selected_option: string | null;
  decision_note: string | null;
  decided_by: string | null;
  created_at: string;
  decided_at: string | null;
  revision: number;
  replaced_by: number | null;
}

interface OrgCaseFullRow {
  key: string;
  area: string;
  title: string;
  state: string;
  cause: string;
  summary: string;
  done_when: string;
  bot_id: string;
  message_id: number | null;
  opened_at: string;
  fixed_at: string | null;
  decision: number;
  incident?: string;
}

export interface CanonicalDecisionPreviewItem {
  id: string;
  source_kind: DecisionSourceKind;
  source_id: string | number;
  owner_lane: "ceo_decision" | "ops_issue";
  state: string;
  is_open: boolean;
  severity_rank: number;
  category: "approval" | "blocked" | "business_impact" | "ops_failure" | "review_due";
  category_label: string;
  title: string;
  detail: string;
  question: string;
  situation: string;
  raised: string;
  options: string[];
  recommend: string;
  reason: string;
  source: string;
  situation_preview: string;
  due_at: string | null;
  is_expired: boolean;
  requester_id: string | null;
  requester_label: string | null;
  created_at: string | null;
  options_count: number;
  has_recommend: boolean;
  has_context_gap: boolean;
  missing_fields: string[];
  duplicate_of_id: string | null;
  duplicate_title_ids: string[];
  linked_ids: string[];
  advisory_related_ids: string[];
  linked_resolved: boolean;
  linked_resolved_reason?: string;
  already_resolved_hint: string | null;
  linked_task_id: number | null;
  linked_approval_id: number | null;
  shown_message_id: number | null;
  room_id: string | null;
  anchor_status: "exact_message" | "exact_room" | "none";
  revision_token: string;
  outcome: string | null;
  action_label: string;
  action_target: string;
}

export interface CanonicalDecisionsSummary {
  canonical_ceo_total: number;
  canonical_ops_total: number;
  formal_approvals_pending: number;
  duplicates_collapsed: number;
  linked_resolved_excluded: number;
  raw_total: number;
  decisions_revision: string;
  ceo_items: CanonicalDecisionPreviewItem[];
  ops_items: CanonicalDecisionPreviewItem[];
}

interface IncidentFullRow {
  target_key: string;
  title: string;
  state: string;
  opened_at: string;
  opened_by: string;
  resolved_at: string | null;
}

interface TaskSummaryRow {
  id: number;
  title: string;
  description: string | null;
  status: string;
  due_at: string | null;
  room_id: string | null;
  assignees_json: string | null;
  created_at: string | null;
  updated_at: string | null;
}

interface TaskUpdateEntry {
  at?: string;
  by?: string;
  kind?: string;
  text?: string;
}

interface TaskFullRow extends TaskSummaryRow {
  updates_json?: string | null;
  latest_update?: string | null;
  source_room_id?: string | null;
  source_message_id?: number | null;
  latest_message_id?: number | null;
  parent_room_id?: string | null;
  created_by?: string | null;
  priority?: string | null;
  completed_at?: string | null;
  revision?: number | null;
  version?: number | null;
  responded_json?: string | null;
  status_changed_at?: string | null;
  status_changed_by?: string | null;
}

interface LedgerRow {
  id: number;
  bot_id: string;
  topic_key: string;
  topic: string;
  status: string;
  summary: string;
  next_action: string;
  task_id: number | null;
  created_at: string;
  updated_at: string;
}

interface MessageRow {
  id: number;
  room_id: string | null;
  from_id: string;
  from_alias: string | null;
  text: string;
  sent_at: string;
}

function parseOptionsJson(raw: string | null | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map((item) => {
        if (typeof item === "string") return item.trim();
        if (item && typeof item === "object" && typeof (item as Record<string, unknown>).label === "string") {
          return String((item as Record<string, unknown>).label).trim();
        }
        return "";
      })
      .filter(Boolean);
  } catch {
    return [];
  }
}

function normalizeTitleKey(raw: string): string {
  return String(raw || "").toLowerCase().replace(/\s+/g, " ").trim();
}

function extractOrgCaseKeyFromPqKey(rawKey: string | null | undefined): string | null {
  const k = String(rawKey || "");
  if (k.startsWith("queue:org-review:case:")) {
    const rest = k.slice("queue:org-review:case:".length);
    return rest || null;
  }
  if (k.startsWith("queue:org-review:")) {
    const rest = k.slice("queue:org-review:".length);
    return rest || null;
  }
  return null;
}

function compareDecisionPriority(
  a: { severity_rank: number; due_at: string | null; id: string },
  b: { severity_rank: number; due_at: string | null; id: string },
): number {
  if (a.severity_rank !== b.severity_rank) return a.severity_rank - b.severity_rank;
  if (a.due_at && b.due_at) return a.due_at.localeCompare(b.due_at);
  if (a.due_at) return -1;
  if (b.due_at) return 1;
  return a.id.localeCompare(b.id);
}

function isExternalApplicationContext(parts: Array<string | null | undefined>): boolean {
  const joined = parts.filter(Boolean).join(" ");
  if (!joined.trim()) return false;
  return /(신청|공고|지원사업|접수|공모|참여기업|해커톤|입찰|출원|선정|모집|\bIR\b|https?:\/\/)/i.test(joined);
}

function hashRevision(parts: ReadonlyArray<string | number | null | undefined>): string {
  return createHash("sha256")
    .update(parts.map((p) => (p === null || p === undefined ? "" : String(p))).join("\u001f"), "utf8")
    .digest("hex")
    .slice(0, 16);
}

function parseDueMs(dueAt: string | null | undefined): number | null {
  const s = String(dueAt || "").trim();
  if (!s) return null;
  const ms = Date.parse(s);
  return Number.isFinite(ms) ? ms : null;
}

function parsePositiveIntId(raw: string): number | null {
  if (!/^\d+$/.test(raw)) return null;
  const n = Number(raw);
  return Number.isSafeInteger(n) && n > 0 ? n : null;
}

function parseAssigneesJson(raw: string | null | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.map((item) => (typeof item === "string" ? item.trim() : "")).filter(Boolean);
  } catch {
    return [];
  }
}

function parseTaskUpdatesJson(raw: string | null | undefined): TaskUpdateEntry[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((item): item is TaskUpdateEntry => Boolean(item && typeof item === "object"));
  } catch {
    return [];
  }
}

function appendTaskUpdateJson(
  raw: string | null | undefined,
  entry: { at: string; by: string; kind: string; text: string },
): string {
  const list = parseTaskUpdatesJson(raw);
  list.push(entry);
  return JSON.stringify(list.slice(-30));
}

function parseDecisionCompositeId(rawId: string): { kind: DecisionSourceKind; sourceId: string } | null {
  const trimmed = String(rawId || "").trim();
  const idx = trimmed.indexOf(":");
  if (idx <= 0 || idx === trimmed.length - 1) return null;
  const prefix = trimmed.slice(0, idx);
  const sourceId = trimmed.slice(idx + 1);
  if (prefix === "question" || prefix === "person_question") {
    return { kind: "person_question", sourceId };
  }
  if (
    prefix === "approval" ||
    prefix === "org_case" ||
    prefix === "incident" ||
    prefix === "task_review" ||
    prefix === "business_review" ||
    prefix === "bot_degraded"
  ) {
    return { kind: prefix, sourceId };
  }
  return null;
}

export function createCeoDecisionsModule(deps: CeoDecisionsDeps) {
  const { db, hubId } = deps;
  const now = deps.now ?? (() => new Date());

  db.run(`
    CREATE TABLE IF NOT EXISTS ceo_decision_actions (
      hub_id TEXT NOT NULL DEFAULT 'default',
      decision_id TEXT NOT NULL,
      idempotency_key TEXT NOT NULL,
      action TEXT NOT NULL,
      actor_id TEXT NOT NULL DEFAULT 'operator',
      outcome_json TEXT NOT NULL,
      created_at TEXT NOT NULL,
      PRIMARY KEY (hub_id, decision_id, idempotency_key)
    )
  `);
  const actCols = new Set(
    (db.query("PRAGMA table_info(ceo_decision_actions)").all() as Array<{ name: string }>).map((c) => c.name),
  );
  if (!actCols.has("actor_id")) {
    db.run("ALTER TABLE ceo_decision_actions ADD COLUMN actor_id TEXT NOT NULL DEFAULT 'operator'");
  }

  function safeQueryAll<T>(sql: string, params: unknown[] = []): T[] {
    try {
      return db.query(sql).all(...params) as T[];
    } catch {
      return [];
    }
  }

  function safeQueryGet<T>(sql: string, params: unknown[] = []): T | null {
    try {
      return (db.query(sql).get(...params) as T | null) ?? null;
    } catch {
      return null;
    }
  }

  function loadMessageWindow(anchorMessageId: number, radius = 2): {
    anchor: MessageRow;
    messages: DecisionContextMessage[];
  } | null {
    const anchor = safeQueryGet<MessageRow>(
      "SELECT id, room_id, from_id, from_alias, text, sent_at FROM messages WHERE id = ?",
      [anchorMessageId],
    );
    if (!anchor) return null;
    const roomId = anchor.room_id;
    let before: MessageRow[] = [];
    let after: MessageRow[] = [];
    if (roomId) {
      before = safeQueryAll<MessageRow>(
        "SELECT id, room_id, from_id, from_alias, text, sent_at FROM messages WHERE room_id = ? AND id < ? ORDER BY id DESC LIMIT ?",
        [roomId, anchor.id, radius],
      ).reverse();
      after = safeQueryAll<MessageRow>(
        "SELECT id, room_id, from_id, from_alias, text, sent_at FROM messages WHERE room_id = ? AND id > ? ORDER BY id ASC LIMIT ?",
        [roomId, anchor.id, radius],
      );
    }
    const combined = [...before, anchor, ...after].map((m) => ({
      id: m.id,
      room_id: m.room_id,
      from_id: m.from_id,
      from_alias: m.from_alias || (m.from_id ? deps.peerLabel(m.from_id) : null),
      text: String(m.text || "").slice(0, 600),
      sent_at: m.sent_at,
      is_anchor: m.id === anchor.id,
    }));
    return { anchor, messages: combined };
  }

  function loadRoomRecentMessages(roomId: string, limit = 5): DecisionContextMessage[] {
    const rows = safeQueryAll<MessageRow>(
      "SELECT id, room_id, from_id, from_alias, text, sent_at FROM messages WHERE room_id = ? ORDER BY id DESC LIMIT ?",
      [roomId, limit],
    ).reverse();
    return rows.map((m) => ({
      id: m.id,
      room_id: m.room_id,
      from_id: m.from_id,
      from_alias: m.from_alias || (m.from_id ? deps.peerLabel(m.from_id) : null),
      text: String(m.text || "").slice(0, 600),
      sent_at: m.sent_at,
      is_anchor: false,
    }));
  }

  function loadLinkedTask(taskId: number | null | undefined): TaskSummaryRow | null {
    if (!taskId) return null;
    return safeQueryGet<TaskSummaryRow>(
      "SELECT id, title, description, status, due_at, room_id, assignees_json, created_at, updated_at FROM tasks WHERE id = ?",
      [taskId],
    );
  }

  function loadLinkedApproval(approvalId: number | null | undefined): ApprovalFullRow | null {
    if (!approvalId) return null;
    return safeQueryGet<ApprovalFullRow>(
      `SELECT id, requester_id, requester_alias, source_room_id, source_message_id, relay_message_id,
              title, summary, status, options_json, selected_option, decision_note, decided_by,
              created_at, decided_at, revision, replaced_by
         FROM human_approvals
        WHERE id = ?`,
      [approvalId],
    );
  }

  function loadLinkedLedgerForQuestion(q: PersonQuestionFullRow): LedgerRow | null {
    if (q.source !== "ledger") return null;
    // Key pattern: `ledger:<bot_id>:<topic_key>` (optional `\n<part>`)
    const baseKey = String(q.key || "").split("\n")[0] || "";
    if (!baseKey.startsWith("ledger:")) return null;
    const rest = baseKey.slice("ledger:".length);
    const sep = rest.indexOf(":");
    if (sep <= 0) return null;
    const botId = rest.slice(0, sep);
    const topicKey = rest.slice(sep + 1);
    return safeQueryGet<LedgerRow>(
      `SELECT id, bot_id, topic_key, topic, status, summary, next_action, task_id, created_at, updated_at
         FROM shared_states
        WHERE bot_id = ? AND topic_key = ?
        ORDER BY id DESC LIMIT 1`,
      [botId, topicKey],
    );
  }

  function resolvePersonQuestionAnchor(
    q: PersonQuestionFullRow,
    linkedTask: TaskSummaryRow | null,
    linkedApproval: ApprovalFullRow | null,
  ): DecisionSourceAnchor {
    const targetBot = (q.bot_id && deps.isValidBot(q.bot_id)) ? q.bot_id : deps.hubBotId;

    // 1. Exact shown_message_id (briefing or direct question message)
    if (q.shown_message_id) {
      const win = loadMessageWindow(q.shown_message_id, 2);
      if (win) {
        const sharedRows = safeQueryAll<{ id: number }>(
          "SELECT id FROM person_questions WHERE hub_id = ? AND shown_message_id = ? ORDER BY id ASC",
          [hubId, q.shown_message_id],
        );
        const sharedIds = sharedRows.map((r) => r.id);
        return {
          status: "exact_message",
          room_id: win.anchor.room_id,
          message_id: win.anchor.id,
          sent_at: win.anchor.sent_at,
          shared_briefing: sharedIds.length > 1,
          shared_question_ids: sharedIds,
          question_id: q.id,
          context_messages: win.messages,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }

    // 1.5 Explicit saved origin anchor on person_questions (for new records)
    if (q.source_message_id) {
      const win = loadMessageWindow(q.source_message_id, 2);
      if (win) {
        return {
          status: "exact_message",
          room_id: win.anchor.room_id || (q.source_room_id || null),
          message_id: win.anchor.id,
          sent_at: win.anchor.sent_at,
          shared_briefing: false,
          shared_question_ids: [q.id],
          question_id: q.id,
          context_messages: win.messages,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }
    if (q.source_room_id && String(q.source_room_id).trim()) {
      const sRoom = String(q.source_room_id).trim();
      return {
        status: "exact_room",
        room_id: sRoom,
        message_id: null,
        sent_at: null,
        shared_briefing: false,
        shared_question_ids: [q.id],
        question_id: q.id,
        context_messages: loadRoomRecentMessages(sRoom, 5),
        reason: null,
        can_request_bot_clarification: true,
        target_bot_id: targetBot,
      };
    }

    // 2. Linked approval's exact source or relay message
    if (linkedApproval) {
      const msgId = linkedApproval.source_message_id || linkedApproval.relay_message_id;
      if (msgId) {
        const win = loadMessageWindow(msgId, 2);
        if (win) {
          return {
            status: "exact_message",
            room_id: win.anchor.room_id || linkedApproval.source_room_id,
            message_id: win.anchor.id,
            sent_at: win.anchor.sent_at,
            shared_briefing: false,
            shared_question_ids: [q.id],
            question_id: q.id,
            context_messages: win.messages,
            reason: null,
            can_request_bot_clarification: true,
            target_bot_id: targetBot,
          };
        }
      }
      if (linkedApproval.source_room_id) {
        return {
          status: "exact_room",
          room_id: linkedApproval.source_room_id,
          message_id: null,
          sent_at: null,
          shared_briefing: false,
          shared_question_ids: [q.id],
          question_id: q.id,
          context_messages: loadRoomRecentMessages(linkedApproval.source_room_id, 5),
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }

    // 3. Linked task room
    if (linkedTask?.room_id) {
      return {
        status: "exact_room",
        room_id: linkedTask.room_id,
        message_id: null,
        sent_at: null,
        shared_briefing: false,
        shared_question_ids: [q.id],
        question_id: q.id,
        context_messages: loadRoomRecentMessages(linkedTask.room_id, 5),
        reason: null,
        can_request_bot_clarification: true,
        target_bot_id: targetBot,
      };
    }

    // 4. Org-review case origin with exact message_id or room:<id>
    const linkedCaseKey = extractOrgCaseKeyFromPqKey(q.key);
    if (linkedCaseKey) {
      const oc = safeQueryGet<OrgCaseFullRow>("SELECT * FROM org_review_cases WHERE key = ?", [linkedCaseKey]);
      if (oc?.message_id) {
        const win = loadMessageWindow(oc.message_id, 2);
        if (win) {
          return {
            status: "exact_message",
            room_id: win.anchor.room_id,
            message_id: win.anchor.id,
            sent_at: win.anchor.sent_at,
            shared_briefing: false,
            shared_question_ids: [q.id],
            question_id: q.id,
            context_messages: win.messages,
            reason: null,
            can_request_bot_clarification: true,
            target_bot_id: targetBot,
          };
        }
      }
      if (linkedCaseKey.startsWith("room:")) {
        const rid = linkedCaseKey.slice("room:".length);
        if (rid) {
          return {
            status: "exact_room",
            room_id: rid,
            message_id: null,
            sent_at: null,
            shared_briefing: false,
            shared_question_ids: [q.id],
            question_id: q.id,
            context_messages: loadRoomRecentMessages(rid, 5),
            reason: null,
            can_request_bot_clarification: true,
            target_bot_id: targetBot,
          };
        }
      }
    }

    // 5. Honest "none" — NEVER fall back to latest direct:<bot> DM!
    return {
      status: "none",
      room_id: null,
      message_id: null,
      sent_at: null,
      shared_briefing: false,
      shared_question_ids: [q.id],
      question_id: q.id,
      context_messages: [],
      reason: "원본 대화방·메시지 연결 근거가 없습니다. 담당 봇에게 근거와 선택지 보완을 요청할 수 있습니다.",
      can_request_bot_clarification: true,
      target_bot_id: targetBot,
    };
  }

  function resolveOrgCaseAnchor(oc: OrgCaseFullRow): DecisionSourceAnchor {
    const targetBot = (oc.bot_id && deps.isValidBot(oc.bot_id)) ? oc.bot_id : deps.hubBotId;
    if (oc.message_id) {
      const win = loadMessageWindow(oc.message_id, 2);
      if (win) {
        return {
          status: "exact_message",
          room_id: win.anchor.room_id,
          message_id: win.anchor.id,
          sent_at: win.anchor.sent_at,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: win.messages,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }
    if (oc.key.startsWith("room:")) {
      const rid = oc.key.slice("room:".length);
      if (rid) {
        return {
          status: "exact_room",
          room_id: rid,
          message_id: null,
          sent_at: null,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: loadRoomRecentMessages(rid, 5),
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }
    if (oc.key.startsWith("task:")) {
      const tid = Number(oc.key.slice("task:".length));
      const tk = Number.isInteger(tid) && tid > 0 ? loadLinkedTask(tid) : null;
      if (tk?.room_id) {
        return {
          status: "exact_room",
          room_id: tk.room_id,
          message_id: null,
          sent_at: null,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: loadRoomRecentMessages(tk.room_id, 5),
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }
    if (oc.key.startsWith("approval:")) {
      const aid = Number(oc.key.slice("approval:".length));
      const ap = Number.isInteger(aid) && aid > 0 ? loadLinkedApproval(aid) : null;
      const mid = ap?.source_message_id || ap?.relay_message_id || null;
      if (mid) {
        const win = loadMessageWindow(mid, 2);
        if (win) {
          return {
            status: "exact_message",
            room_id: win.anchor.room_id || ap?.source_room_id || null,
            message_id: win.anchor.id,
            sent_at: win.anchor.sent_at,
            shared_briefing: false,
            shared_question_ids: [],
            question_id: null,
            context_messages: win.messages,
            reason: null,
            can_request_bot_clarification: true,
            target_bot_id: targetBot,
          };
        }
      }
    }
    return {
      status: "none",
      room_id: null,
      message_id: null,
      sent_at: null,
      shared_briefing: false,
      shared_question_ids: [],
      question_id: null,
      context_messages: [],
      reason: "원본 대화방·메시지 연결 근거가 없습니다.",
      can_request_bot_clarification: true,
      target_bot_id: targetBot,
    };
  }

  function resolveApprovalAnchor(ap: ApprovalFullRow): DecisionSourceAnchor {
    const targetBot = (ap.requester_id && deps.isValidBot(ap.requester_id)) ? ap.requester_id : deps.hubBotId;
    const mid = ap.source_message_id || ap.relay_message_id;
    if (mid) {
      const win = loadMessageWindow(mid, 2);
      if (win) {
        return {
          status: "exact_message",
          room_id: win.anchor.room_id || ap.source_room_id,
          message_id: win.anchor.id,
          sent_at: win.anchor.sent_at,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: win.messages,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: targetBot,
        };
      }
    }
    if (ap.source_room_id) {
      return {
        status: "exact_room",
        room_id: ap.source_room_id,
        message_id: null,
        sent_at: null,
        shared_briefing: false,
        shared_question_ids: [],
        question_id: null,
        context_messages: loadRoomRecentMessages(ap.source_room_id, 5),
        reason: null,
        can_request_bot_clarification: true,
        target_bot_id: targetBot,
      };
    }
    return {
      status: "none",
      room_id: null,
      message_id: null,
      sent_at: null,
      shared_briefing: false,
      shared_question_ids: [],
      question_id: null,
      context_messages: [],
      reason: "원본 대화방·메시지 연결 근거가 없습니다.",
      can_request_bot_clarification: true,
      target_bot_id: targetBot,
    };
  }

  function resolveTaskReviewAnchor(tk: TaskFullRow, assignees: string[]): DecisionSourceAnchor {
    const preferredBot = assignees.find((id) => id !== deps.hubBotId && deps.isValidBot(id))
      ?? assignees.find((id) => deps.isValidBot(id))
      ?? deps.hubBotId;

    if (tk.latest_message_id) {
      const win = loadMessageWindow(tk.latest_message_id, 2);
      if (win) {
        return {
          status: "exact_message",
          room_id: win.anchor.room_id || tk.room_id || tk.source_room_id || null,
          message_id: win.anchor.id,
          sent_at: win.anchor.sent_at,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: win.messages,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: preferredBot,
        };
      }
    }

    const taskRoom = String(tk.room_id || "").trim();
    if (taskRoom) {
      const roomMsgs = loadRoomRecentMessages(taskRoom, 5);
      if (roomMsgs.length > 0) {
        return {
          status: "exact_room",
          room_id: taskRoom,
          message_id: null,
          sent_at: null,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: roomMsgs,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: preferredBot,
        };
      }
    }

    if (tk.source_message_id) {
      const win = loadMessageWindow(tk.source_message_id, 2);
      if (win) {
        return {
          status: "exact_message",
          room_id: win.anchor.room_id || taskRoom || tk.source_room_id || null,
          message_id: win.anchor.id,
          sent_at: win.anchor.sent_at,
          shared_briefing: false,
          shared_question_ids: [],
          question_id: null,
          context_messages: win.messages,
          reason: null,
          can_request_bot_clarification: true,
          target_bot_id: preferredBot,
        };
      }
    }

    if (taskRoom) {
      return {
        status: "exact_room",
        room_id: taskRoom,
        message_id: null,
        sent_at: null,
        shared_briefing: false,
        shared_question_ids: [],
        question_id: null,
        context_messages: [],
        reason: null,
        can_request_bot_clarification: true,
        target_bot_id: preferredBot,
      };
    }

    const sourceRoom = String(tk.source_room_id || "").trim();
    if (sourceRoom) {
      return {
        status: "exact_room",
        room_id: sourceRoom,
        message_id: null,
        sent_at: null,
        shared_briefing: false,
        shared_question_ids: [],
        question_id: null,
        context_messages: loadRoomRecentMessages(sourceRoom, 5),
        reason: null,
        can_request_bot_clarification: true,
        target_bot_id: preferredBot,
      };
    }

    return {
      status: "none",
      room_id: null,
      message_id: null,
      sent_at: null,
      shared_briefing: false,
      shared_question_ids: [],
      question_id: null,
      context_messages: [],
      reason: "업무에 연결된 대화방·메시지 근거가 없습니다. 담당 봇에게 완료 근거와 추가 설명을 요청할 수 있습니다.",
      can_request_bot_clarification: true,
      target_bot_id: preferredBot,
    };
  }

  function revisionForQuestion(q: PersonQuestionFullRow): string {
    return hashRevision([
      "pq", q.id, q.state, q.outcome, q.closed_at, q.next_at,
      q.approval_id, q.options_json, q.question, q.situation, q.due_at,
    ]);
  }

  function revisionForOrgCase(oc: OrgCaseFullRow): string {
    return hashRevision(["oc", oc.key, oc.state, oc.fixed_at, oc.summary, oc.cause]);
  }

  function revisionForIncident(inc: IncidentFullRow): string {
    return hashRevision(["inc", inc.target_key, inc.state, inc.resolved_at, inc.title]);
  }

  function revisionForTaskReview(tk: Pick<TaskSummaryRow, "id" | "status" | "updated_at">): string {
    return hashRevision(["tk", tk.id, tk.status, tk.updated_at]);
  }

  function queryByKeys<T, K>(
    values: Iterable<K>,
    buildSql: (placeholders: string) => string,
    prefixParams: unknown[] = [],
  ): T[] {
    const unique = [...new Set(values)];
    if (unique.length === 0) return [];
    const out: T[] = [];
    const chunkSize = 400;
    for (let i = 0; i < unique.length; i += chunkSize) {
      const chunk = unique.slice(i, i + chunkSize);
      const placeholders = chunk.map(() => "?").join(", ");
      const rows = safeQueryAll<T>(buildSql(placeholders), [...prefixParams, ...chunk]);
      for (const r of rows) out.push(r);
    }
    return out;
  }

  function collectAllDecisionItems(statusScope: "open" | "resolved" | "expired" | "all"): CanonicalDecisionPreviewItem[] {
    const nowMs = now().getTime();
    const includeOpen = statusScope === "open" || statusScope === "expired" || statusScope === "all";
    const includeResolved = statusScope === "resolved" || statusScope === "all";

    const approvals = safeQueryAll<ApprovalFullRow>(
      includeOpen && includeResolved
        ? "SELECT id, requester_id, requester_alias, source_room_id, source_message_id, relay_message_id, title, summary, status, options_json, selected_option, decision_note, decided_by, created_at, decided_at, revision, replaced_by FROM human_approvals ORDER BY id DESC LIMIT 200"
        : includeOpen
          ? "SELECT id, requester_id, requester_alias, source_room_id, source_message_id, relay_message_id, title, summary, status, options_json, selected_option, decision_note, decided_by, created_at, decided_at, revision, replaced_by FROM human_approvals WHERE status = 'pending' ORDER BY id ASC"
          : "SELECT id, requester_id, requester_alias, source_room_id, source_message_id, relay_message_id, title, summary, status, options_json, selected_option, decision_note, decided_by, created_at, decided_at, revision, replaced_by FROM human_approvals WHERE status != 'pending' ORDER BY id DESC LIMIT 100",
    );

    const questions = safeQueryAll<PersonQuestionFullRow>(
      includeOpen && includeResolved
        ? "SELECT * FROM person_questions WHERE hub_id = ? ORDER BY id ASC"
        : includeOpen
          ? "SELECT * FROM person_questions WHERE hub_id = ? AND state IN ('new', 'open') ORDER BY id ASC"
          : "SELECT * FROM person_questions WHERE hub_id = ? AND state NOT IN ('new', 'open') ORDER BY id DESC LIMIT 100",
      [hubId],
    );

    const orgCases = safeQueryAll<OrgCaseFullRow>(
      includeOpen && includeResolved
        ? "SELECT * FROM org_review_cases ORDER BY opened_at DESC LIMIT 200"
        : includeOpen
          ? "SELECT * FROM org_review_cases WHERE state IN ('problem', 'person') ORDER BY opened_at DESC"
          : "SELECT * FROM org_review_cases WHERE state NOT IN ('problem', 'person') ORDER BY opened_at DESC LIMIT 100",
    );

    const incidents = safeQueryAll<IncidentFullRow>(
      includeOpen && includeResolved
        ? "SELECT target_key, title, state, opened_at, opened_by, resolved_at FROM hub_open_incidents ORDER BY opened_at DESC LIMIT 200"
        : includeOpen
          ? "SELECT target_key, title, state, opened_at, opened_by, resolved_at FROM hub_open_incidents WHERE state = 'open' ORDER BY opened_at DESC"
          : "SELECT target_key, title, state, opened_at, opened_by, resolved_at FROM hub_open_incidents WHERE state != 'open' ORDER BY opened_at DESC LIMIT 100",
    );

    const taskReviews = includeOpen
      ? safeQueryAll<TaskSummaryRow>(
          "SELECT id, title, description, status, due_at, room_id, assignees_json, created_at, updated_at FROM tasks WHERE status = 'review' ORDER BY id DESC",
        )
      : [];

    // --- Batched, zero-N+1 cross-table lookups for all 5 authoritative relationships ---
    const neededTaskIds = new Set<number>();
    const neededApprovalIds = new Set<number>();
    const neededOrgCaseKeys = new Set<string>();
    const neededFollowsIds = new Set<number>();
    const neededPqKeysForOrgCases = new Set<string>();

    const approvalMap = new Map<number, ApprovalFullRow>();
    for (const ap of approvals) approvalMap.set(ap.id, ap);

    const taskMap = new Map<number, TaskSummaryRow>();
    for (const tk of taskReviews) taskMap.set(tk.id, tk);

    const orgCaseMap = new Map<string, OrgCaseFullRow>();
    const openOcByKey = new Map<string, OrgCaseFullRow>();
    const openOcIdsByIncidentTitle = new Map<string, string[]>();
    for (const oc of orgCases) {
      orgCaseMap.set(oc.key, oc);
      if (oc.state === "problem" || oc.state === "person") {
        openOcByKey.set(oc.key, oc);
        const incTitle = String(oc.incident || "").trim();
        if (incTitle) {
          const list = openOcIdsByIncidentTitle.get(incTitle) ?? [];
          list.push(`org_case:${oc.key}`);
          openOcIdsByIncidentTitle.set(incTitle, list);
        }
      }
      neededPqKeysForOrgCases.add(`queue:org-review:case:${oc.key}`);
      neededPqKeysForOrgCases.add(`queue:org-review:${oc.key}`);
      if (oc.key.startsWith("task:")) {
        const tid = Number(oc.key.slice("task:".length));
        if (Number.isInteger(tid) && tid > 0 && !taskMap.has(tid)) neededTaskIds.add(tid);
      } else if (oc.key.startsWith("approval:")) {
        const aid = Number(oc.key.slice("approval:".length));
        if (Number.isInteger(aid) && aid > 0 && !approvalMap.has(aid)) neededApprovalIds.add(aid);
      }
    }

    const openIncIdsByTitle = new Map<string, string[]>();
    for (const inc of incidents) {
      if (inc.state === "open") {
        const incTitle = String(inc.title || "").trim();
        if (incTitle) {
          const list = openIncIdsByTitle.get(incTitle) ?? [];
          list.push(`incident:${inc.target_key}`);
          openIncIdsByTitle.set(incTitle, list);
        }
      }
    }

    const pqStateById = new Map<number, string>();
    const pqByKeyList = new Map<string, Array<{ id: number; key: string; state: string }>>();
    const openPqByTaskId = new Map<number, PersonQuestionFullRow>();
    const openPqTitleIds = new Map<string, number[]>();

    for (const q of questions) {
      pqStateById.set(q.id, q.state);
      const list = pqByKeyList.get(q.key) ?? [];
      list.push({ id: q.id, key: q.key, state: q.state });
      pqByKeyList.set(q.key, list);

      if (q.task_id && !taskMap.has(q.task_id)) neededTaskIds.add(q.task_id);
      if (q.approval_id && !approvalMap.has(q.approval_id)) neededApprovalIds.add(q.approval_id);
      const linkedOcKey = extractOrgCaseKeyFromPqKey(q.key);
      if (linkedOcKey && !orgCaseMap.has(linkedOcKey)) neededOrgCaseKeys.add(linkedOcKey);
      if (q.follows) neededFollowsIds.add(q.follows);

      if (q.state === "new" || q.state === "open") {
        if (q.task_id && !openPqByTaskId.has(q.task_id)) openPqByTaskId.set(q.task_id, q);
        const tk = normalizeTitleKey(q.title || q.question);
        if (tk) {
          const tList = openPqTitleIds.get(tk) ?? [];
          tList.push(q.id);
          openPqTitleIds.set(tk, tList);
        }
      }
    }

    // Batch fetch missing tasks
    for (const tk of queryByKeys<TaskSummaryRow, number>(
      neededTaskIds,
      (ph) => `SELECT id, title, description, status, due_at, room_id, assignees_json, created_at, updated_at FROM tasks WHERE id IN (${ph})`,
    )) {
      taskMap.set(tk.id, tk);
    }

    // Batch fetch missing approvals (including already-decided ones)
    for (const ap of queryByKeys<ApprovalFullRow, number>(
      neededApprovalIds,
      (ph) => `SELECT id, requester_id, requester_alias, source_room_id, source_message_id, relay_message_id, title, summary, status, options_json, selected_option, decision_note, decided_by, created_at, decided_at, revision, replaced_by FROM human_approvals WHERE id IN (${ph})`,
    )) {
      approvalMap.set(ap.id, ap);
    }

    // Batch fetch missing org_review_cases (including already-resolved/fixed/closed ones)
    for (const oc of queryByKeys<OrgCaseFullRow, string>(
      neededOrgCaseKeys,
      (ph) => `SELECT * FROM org_review_cases WHERE key IN (${ph})`,
    )) {
      orgCaseMap.set(oc.key, oc);
    }

    // Batch fetch missing parent questions referenced by `follows`
    const missingFollowsIds = [...neededFollowsIds].filter((id) => !pqStateById.has(id));
    for (const pq of queryByKeys<{ id: number; state: string }, number>(
      missingFollowsIds,
      (ph) => `SELECT id, state FROM person_questions WHERE hub_id = ? AND id IN (${ph})`,
      [hubId],
    )) {
      pqStateById.set(pq.id, pq.state);
    }

    // Batch fetch any non-loaded person_questions matching org_review_cases keys (to detect question_already_handled)
    const missingPqKeys = [...neededPqKeysForOrgCases].filter((k) => !pqByKeyList.has(k));
    for (const pq of queryByKeys<{ id: number; key: string; state: string }, string>(
      missingPqKeys,
      (ph) => `SELECT id, key, state FROM person_questions WHERE hub_id = ? AND key IN (${ph}) ORDER BY id DESC`,
      [hubId],
    )) {
      const list = pqByKeyList.get(pq.key) ?? [];
      list.push(pq);
      pqByKeyList.set(pq.key, list);
    }

    const items: CanonicalDecisionPreviewItem[] = [];

    for (const ap of approvals) {
      const opts = parseOptionsJson(ap.options_json);
      const isOpen = ap.status === "pending";
      const hasAnchorMsg = Boolean(ap.source_message_id || ap.relay_message_id);
      const anchorStatus: CanonicalDecisionPreviewItem["anchor_status"] = hasAnchorMsg
        ? "exact_message"
        : (ap.source_room_id ? "exact_room" : "none");
      items.push({
        id: `approval:${ap.id}`,
        source_kind: "approval",
        source_id: ap.id,
        owner_lane: "ceo_decision",
        state: ap.status,
        is_open: isOpen,
        severity_rank: 1,
        category: "approval",
        category_label: "승인 대기",
        title: ap.title || `승인 #${ap.id}`,
        detail: String(ap.summary || "").slice(0, 240),
        question: ap.title || "",
        situation: String(ap.summary || ""),
        raised: String(ap.summary || ""),
        options: opts,
        recommend: "",
        reason: "",
        source: "approval",
        situation_preview: String(ap.summary || "").slice(0, 260),
        due_at: null,
        is_expired: false,
        requester_id: ap.requester_id || null,
        requester_label: ap.requester_alias || (ap.requester_id ? deps.peerLabel(ap.requester_id) : null),
        created_at: ap.created_at || null,
        options_count: opts.length,
        has_recommend: false,
        has_context_gap: !String(ap.summary || "").trim(),
        missing_fields: !String(ap.summary || "").trim() ? ["상황 설명"] : [],
        duplicate_of_id: ap.replaced_by ? `approval:${ap.replaced_by}` : null,
        duplicate_title_ids: [],
        linked_ids: [],
        advisory_related_ids: [],
        linked_resolved: false,
        already_resolved_hint: null,
        linked_task_id: null,
        linked_approval_id: ap.id,
        shown_message_id: ap.source_message_id || ap.relay_message_id || null,
        room_id: ap.source_room_id || null,
        anchor_status: anchorStatus,
        revision_token: hashRevision(["ap", ap.id, ap.revision, ap.status, ap.selected_option]),
        outcome: ap.selected_option || ap.decision_note || null,
        action_label: "승인 검토",
        action_target: `/api/approvals/${ap.id}`,
      });
    }

    for (const q of questions) {
      const opts = parseOptionsJson(q.options_json);
      const dueMs = parseDueMs(q.due_at);
      const isExpired = q.state === "expired" || Boolean(dueMs !== null && dueMs < nowMs);
      const isOpen = q.state === "new" || q.state === "open";
      const linkedTask = q.task_id ? (taskMap.get(q.task_id) ?? null) : null;
      const linkedApproval = q.approval_id ? (approvalMap.get(q.approval_id) ?? null) : null;
      const linkedOcKey = extractOrgCaseKeyFromPqKey(q.key);
      const linkedOc = linkedOcKey ? (orgCaseMap.get(linkedOcKey) ?? null) : null;
      const sit = String(q.situation || "").trim();
      const qText = String(q.question || "").trim();
      const hasSituation = Boolean(sit || String(q.raised || "").trim());
      const missing: string[] = [];
      if (!hasSituation) missing.push("상황 설명");
      if (opts.length === 0) missing.push("선택지");

      let alreadyResolvedHint: string | null = null;
      let linkedResolved = false;
      let linkedResolvedReason: string | undefined;
      let duplicateOfId: string | null = null;

      if (isOpen) {
        // (a) person_questions <-> human_approvals
        if (linkedApproval) {
          if (linkedApproval.status === "pending") {
            duplicateOfId = `approval:${linkedApproval.id}`;
          } else {
            linkedResolved = true;
            linkedResolvedReason = "approval_already_decided";
            alreadyResolvedHint = `연결 승인 #${linkedApproval.id}이(가) 이미 '${linkedApproval.status}' 처리되었습니다.`;
          }
        }
        // (c) person_questions <-> tasks (done/cancelled => linked_resolved)
        if (!linkedResolved && linkedTask && (linkedTask.status === "done" || linkedTask.status === "cancelled")) {
          linkedResolved = true;
          linkedResolvedReason = "linked_task_done";
          alreadyResolvedHint = `연결 업무 #${linkedTask.id}이(가) 이미 '${linkedTask.status}' 상태입니다.`;
        }
        // (b) person_questions <-> org_review_cases (resolved/fixed/closed/cancelled => linked_resolved)
        if (
          !linkedResolved &&
          linkedOc &&
          (linkedOc.state === "fixed" || linkedOc.state === "closed" || linkedOc.state === "resolved" || linkedOc.state === "cancelled")
        ) {
          linkedResolved = true;
          linkedResolvedReason = "org_case_already_resolved";
          alreadyResolvedHint = `연결 조직 케이스 '${linkedOc.key}'이(가) 이미 '${linkedOc.state}' 상태입니다.`;
        }
        // (d) person_questions.follows
        if (q.follows) {
          const parentState = pqStateById.get(q.follows);
          if (parentState && parentState !== "new" && parentState !== "open") {
            if (!linkedResolved) {
              linkedResolved = true;
              linkedResolvedReason = "parent_question_closed";
              alreadyResolvedHint = `선행 질문 #${q.follows}이(가) 이미 '${parentState}' 상태입니다.`;
            }
          } else if (parentState && !duplicateOfId) {
            duplicateOfId = `question:${q.follows}`;
          }
        }
      }

      const anchorStatus: CanonicalDecisionPreviewItem["anchor_status"] =
        q.shown_message_id || q.source_message_id || linkedApproval?.source_message_id || linkedApproval?.relay_message_id
          ? "exact_message"
          : (q.source_room_id || linkedTask?.room_id || linkedApproval?.source_room_id || (linkedOcKey && linkedOcKey.startsWith("room:"))
              ? "exact_room"
              : "none");
      if (anchorStatus === "none") missing.push("원본 대화 연결 근거");

      const tk = normalizeTitleKey(q.title || q.question);
      const sameTitles = (openPqTitleIds.get(tk) ?? []).filter((id) => id !== q.id).map((id) => `question:${id}`);
      const summaryParts = [sit || String(q.raised || "").trim(), qText].filter((s, idx, arr) => s && arr.indexOf(s) === idx);
      const richDetail = summaryParts.join(" · ").slice(0, 320);

      const item: CanonicalDecisionPreviewItem = {
        id: `question:${q.id}`,
        source_kind: "person_question",
        source_id: q.id,
        owner_lane: "ceo_decision",
        state: q.state,
        is_open: isOpen,
        severity_rank: 2,
        category: "blocked",
        category_label: "대표 확인 필요",
        title: q.title || q.question.slice(0, 80) || `확인 질문 #${q.id}`,
        detail: richDetail,
        question: qText,
        situation: sit,
        raised: String(q.raised || ""),
        options: opts,
        recommend: String(q.recommend || ""),
        reason: String(q.reason || ""),
        source: q.source || "",
        situation_preview: String(q.situation || q.raised || "").slice(0, 260),
        due_at: q.due_at || null,
        is_expired: isExpired,
        requester_id: q.bot_id || null,
        requester_label: q.bot_id ? deps.peerLabel(q.bot_id) : "허브봇",
        created_at: q.created_at || null,
        options_count: opts.length,
        has_recommend: Boolean(String(q.recommend || "").trim()),
        has_context_gap: missing.length > 0,
        missing_fields: missing,
        duplicate_of_id: linkedResolved ? null : duplicateOfId,
        duplicate_title_ids: sameTitles,
        linked_ids: [],
        advisory_related_ids: [],
        linked_resolved: linkedResolved,
        ...(linkedResolvedReason ? { linked_resolved_reason: linkedResolvedReason } : {}),
        already_resolved_hint: alreadyResolvedHint,
        linked_task_id: q.task_id,
        linked_approval_id: q.approval_id,
        shown_message_id: q.shown_message_id,
        room_id: q.source_room_id || linkedTask?.room_id || linkedApproval?.source_room_id || null,
        anchor_status: anchorStatus,
        revision_token: revisionForQuestion(q),
        outcome: q.outcome || null,
        action_label: opts.length > 0 ? "상세 · 답변" : "상세 · 보완",
        action_target: `/api/executive-overview/decisions/question:${q.id}`,
      };
      items.push(item);
    }

    for (const oc of orgCases) {
      const isOpen = oc.state === "problem" || oc.state === "person";
      const matchingPqs = [
        ...(pqByKeyList.get(`queue:org-review:case:${oc.key}`) ?? []),
        ...(pqByKeyList.get(`queue:org-review:${oc.key}`) ?? []),
      ];
      const openPqDup = matchingPqs.find((p) => p.state === "new" || p.state === "open") ?? null;
      const handledPq = matchingPqs.find(
        (p) => p.state === "answered" || p.state === "settled" || p.state === "closed" || p.state === "expired",
      ) ?? null;

      let alreadyResolvedHint: string | null = null;
      let linkedResolved = false;
      let linkedResolvedReason: string | undefined;
      let duplicateOfId: string | null = null;

      if (isOpen) {
        if (openPqDup) {
          // (b) Both open: person_question is authoritative primary
          duplicateOfId = `question:${openPqDup.id}`;
        } else if (handledPq) {
          linkedResolved = true;
          linkedResolvedReason = "question_already_handled";
          alreadyResolvedHint = `연결 대표 확인 질문 #${handledPq.id}이(가) 이미 '${handledPq.state}' 처리되었습니다.`;
        }
        if (!linkedResolved && oc.key.startsWith("approval:")) {
          const aid = Number(oc.key.slice("approval:".length));
          const ap = Number.isInteger(aid) && aid > 0 ? (approvalMap.get(aid) ?? null) : null;
          if (ap && ap.status !== "pending") {
            linkedResolved = true;
            linkedResolvedReason = "approval_already_decided";
            alreadyResolvedHint = `연결 승인 #${ap.id}이(가) 이미 '${ap.status}' 상태입니다.`;
          }
        } else if (!linkedResolved && oc.key.startsWith("task:")) {
          const tid = Number(oc.key.slice("task:".length));
          const tk = Number.isInteger(tid) && tid > 0 ? (taskMap.get(tid) ?? null) : null;
          if (tk && (tk.status === "done" || tk.status === "cancelled")) {
            linkedResolved = true;
            linkedResolvedReason = "linked_task_done";
            alreadyResolvedHint = `연결 업무 #${tk.id}이(가) 이미 '${tk.status}' 상태입니다.`;
          }
        }
      }

      const ocIncTitle = String(oc.incident || "").trim();
      const exactIncKey = oc.key.startsWith("incident:") ? oc.key.slice("incident:".length).trim() : "";
      const advisoryRelatedForOc = isOpen && ocIncTitle
        ? [...new Set((openIncIdsByTitle.get(ocIncTitle) ?? []).filter((incId) => incId !== `incident:${exactIncKey}`))].sort()
        : [];
      const ocOutcome = oc.state === "cancelled"
        ? "취소(불필요)"
        : oc.state === "closed"
          ? "종결됨"
          : (oc.fixed_at ? `해결됨 (${oc.fixed_at})` : null);
      const anchorStatus: CanonicalDecisionPreviewItem["anchor_status"] = oc.message_id
        ? "exact_message"
        : (oc.key.startsWith("room:") ? "exact_room" : "none");
      items.push({
        id: `org_case:${oc.key}`,
        source_kind: "org_case",
        source_id: oc.key,
        owner_lane: oc.decision ? "ceo_decision" : "ops_issue",
        state: oc.state,
        is_open: isOpen,
        severity_rank: 2,
        category: oc.decision ? "business_impact" : "blocked",
        category_label: oc.decision ? "조직 결정 필요" : "조직 이슈",
        title: oc.title || oc.key,
        detail: String(oc.summary || oc.cause || "").slice(0, 320),
        question: oc.done_when || oc.cause || "",
        situation: String(oc.summary || ""),
        raised: String(oc.cause || ""),
        options: [],
        recommend: "",
        reason: "",
        source: "org_review",
        situation_preview: String(oc.summary || oc.cause || "").slice(0, 260),
        due_at: null,
        is_expired: false,
        requester_id: oc.bot_id || null,
        requester_label: oc.bot_id ? deps.peerLabel(oc.bot_id) : "조직 점검",
        created_at: oc.opened_at || null,
        options_count: 0,
        has_recommend: false,
        has_context_gap: anchorStatus === "none",
        missing_fields: anchorStatus === "none" ? ["선택지", "원본 대화 연결 근거"] : ["선택지"],
        duplicate_of_id: linkedResolved ? null : duplicateOfId,
        duplicate_title_ids: [],
        linked_ids: [],
        advisory_related_ids: advisoryRelatedForOc,
        linked_resolved: linkedResolved,
        ...(linkedResolvedReason ? { linked_resolved_reason: linkedResolvedReason } : {}),
        already_resolved_hint: alreadyResolvedHint,
        linked_task_id: oc.key.startsWith("task:") ? (Number(oc.key.slice("task:".length)) || null) : null,
        linked_approval_id: oc.key.startsWith("approval:") ? (Number(oc.key.slice("approval:".length)) || null) : null,
        shown_message_id: oc.message_id,
        room_id: oc.key.startsWith("room:") ? oc.key.slice("room:".length) : null,
        anchor_status: anchorStatus,
        revision_token: revisionForOrgCase(oc),
        outcome: ocOutcome,
        action_label: "상세 확인",
        action_target: `/api/executive-overview/decisions/org_case:${encodeURIComponent(oc.key)}`,
      });
    }

    for (const inc of incidents) {
      const isOpen = inc.state === "open";
      const trimmedTargetKey = String(inc.target_key || "").trim();
      const incTitle = String(inc.title || "").trim();
      // (e) STRICT explicit-key authoritative linking ONLY: oc.key === 'incident:' + inc.target_key.
      // Title-only matches (trim(oc.incident) === trim(inc.title)) are NEVER collapsed or mutated —
      // they are surfaced purely as non-authoritative `advisory_related_ids`.
      const exactMatchedOc = isOpen && trimmedTargetKey
        ? (openOcByKey.get(`incident:${inc.target_key}`) ?? openOcByKey.get(`incident:${trimmedTargetKey}`) ?? null)
        : null;
      const advisoryRelatedForInc = isOpen && incTitle
        ? [...new Set((openOcIdsByIncidentTitle.get(incTitle) ?? []).filter(
            (ocId) => !exactMatchedOc || ocId !== `org_case:${exactMatchedOc.key}`,
          ))].sort()
        : [];
      const incOutcome = inc.state === "dismissed"
        ? "취소·제외 처리됨"
        : (inc.resolved_at ? `해소됨 (${inc.resolved_at})` : null);
      items.push({
        id: `incident:${inc.target_key}`,
        source_kind: "incident",
        source_id: inc.target_key,
        owner_lane: "ops_issue",
        state: inc.state,
        is_open: isOpen,
        severity_rank: 3,
        category: "ops_failure",
        category_label: "운영 장애",
        title: inc.title || inc.target_key,
        detail: `감지 시각: ${inc.opened_at} (${inc.opened_by || "hubbot"})`,
        question: "장애 해소 여부 확인 필요",
        situation: `감지 시각: ${inc.opened_at} (${inc.opened_by || "hubbot"})`,
        raised: inc.title || inc.target_key,
        options: [],
        recommend: "",
        reason: "",
        source: "incident",
        situation_preview: `감지 시각: ${inc.opened_at} (${inc.opened_by || "hubbot"})`,
        due_at: null,
        is_expired: false,
        requester_id: inc.opened_by || null,
        requester_label: inc.opened_by ? deps.peerLabel(inc.opened_by) : "허브봇",
        created_at: inc.opened_at || null,
        options_count: 0,
        has_recommend: false,
        has_context_gap: true,
        missing_fields: ["선택지", "원본 대화 연결 근거"],
        duplicate_of_id: exactMatchedOc ? `org_case:${exactMatchedOc.key}` : null,
        duplicate_title_ids: [],
        linked_ids: [],
        advisory_related_ids: advisoryRelatedForInc,
        linked_resolved: false,
        already_resolved_hint: null,
        linked_task_id: null,
        linked_approval_id: null,
        shown_message_id: null,
        room_id: `direct:${deps.hubBotId}`,
        anchor_status: "none",
        revision_token: revisionForIncident(inc),
        outcome: incOutcome,
        action_label: "장애 확인",
        action_target: `/api/executive-overview/decisions/incident:${encodeURIComponent(inc.target_key)}`,
      });
    }

    for (const tk of taskReviews) {
      const dueMs = parseDueMs(tk.due_at);
      let firstAssignee: string | null = null;
      try {
        const arr = JSON.parse(tk.assignees_json || "[]");
        if (Array.isArray(arr) && arr.length > 0 && typeof arr[0] === "string") firstAssignee = arr[0];
      } catch { /* ignore */ }
      // (c) person_questions <-> tasks (status === 'review'): question:<qid> is primary
      const linkedOpenPq = openPqByTaskId.get(tk.id) ?? null;
      items.push({
        id: `task_review:${tk.id}`,
        source_kind: "task_review",
        source_id: tk.id,
        owner_lane: "ceo_decision",
        state: tk.status,
        is_open: true,
        severity_rank: 4,
        category: "review_due",
        category_label: "완료 검토",
        title: tk.title,
        detail: tk.due_at ? `마감: ${tk.due_at}` : "완료 승인 대기 중",
        question: "완료 승인 검토 필요",
        situation: String(tk.description || ""),
        raised: String(tk.description || ""),
        options: [],
        recommend: "",
        reason: "",
        source: "task",
        situation_preview: String(tk.description || (tk.due_at ? `마감: ${tk.due_at}` : "완료 승인 대기 중")).slice(0, 260),
        due_at: tk.due_at || null,
        is_expired: Boolean(dueMs !== null && dueMs < nowMs),
        requester_id: firstAssignee,
        requester_label: firstAssignee ? deps.peerLabel(firstAssignee) : null,
        created_at: tk.created_at || null,
        options_count: 0,
        has_recommend: false,
        has_context_gap: false,
        missing_fields: [],
        duplicate_of_id: linkedOpenPq ? `question:${linkedOpenPq.id}` : null,
        duplicate_title_ids: [],
        linked_ids: [],
        advisory_related_ids: [],
        linked_resolved: false,
        already_resolved_hint: null,
        linked_task_id: tk.id,
        linked_approval_id: null,
        shown_message_id: null,
        room_id: tk.room_id || null,
        anchor_status: tk.room_id ? "exact_room" : "none",
        revision_token: revisionForTaskReview(tk),
        outcome: null,
        action_label: "업무 검토",
        action_target: `/api/executive-overview/decisions/task_review:${tk.id}`,
      });
    }

    // --- Resolve transitive duplicate chains (e.g. incident -> org_case -> question) to root primary ---
    const openById = new Map<string, CanonicalDecisionPreviewItem>();
    for (const item of items) {
      if (item.is_open) openById.set(item.id, item);
    }
    const linkedIdsByPrimary = new Map<string, Set<string>>();
    for (const item of items) {
      if (!item.is_open || item.linked_resolved || !item.duplicate_of_id) continue;
      let cur = item.duplicate_of_id;
      const visited = new Set<string>([item.id]);
      while (openById.has(cur)) {
        const parent = openById.get(cur)!;
        if (
          parent.duplicate_of_id &&
          !visited.has(parent.duplicate_of_id) &&
          openById.has(parent.duplicate_of_id)
        ) {
          visited.add(cur);
          cur = parent.duplicate_of_id;
        } else {
          break;
        }
      }
      if (openById.has(cur) && cur !== item.id) {
        item.duplicate_of_id = cur;
        let set = linkedIdsByPrimary.get(cur);
        if (!set) {
          set = new Set<string>();
          linkedIdsByPrimary.set(cur, set);
        }
        set.add(item.id);
      } else {
        // Target is not an open item in the current queue; clear stale pointer so no item is silently dropped.
        item.duplicate_of_id = null;
      }
    }
    for (const [primaryId, childIds] of linkedIdsByPrimary.entries()) {
      const primary = openById.get(primaryId);
      if (primary) {
        primary.linked_ids = [...childIds].sort();
      }
    }

    return items;
  }

  function summarizeCanonicalOpenItems(openItems: CanonicalDecisionPreviewItem[]): CanonicalDecisionsSummary {
    let duplicatesCollapsed = 0;
    let linkedResolvedExcluded = 0;
    const ceoItems: CanonicalDecisionPreviewItem[] = [];
    const opsItems: CanonicalDecisionPreviewItem[] = [];

    for (const item of openItems) {
      if (!item.is_open) continue;
      if (item.linked_resolved) {
        linkedResolvedExcluded += 1;
        continue;
      }
      if (item.duplicate_of_id) {
        duplicatesCollapsed += 1;
        continue;
      }
      if (item.owner_lane === "ceo_decision") ceoItems.push(item);
      else opsItems.push(item);
    }

    ceoItems.sort(compareDecisionPriority);
    opsItems.sort(compareDecisionPriority);

    const canonicalAllSorted = [...ceoItems, ...opsItems].sort((a, b) => a.id.localeCompare(b.id));
    const decisionsRevision = hashRevision(
      canonicalAllSorted.map((item) => `${item.id}\u001e${item.state}\u001e${item.revision_token}`),
    );
    const formalApprovalsPending = ceoItems.filter((item) => item.source_kind === "approval").length;

    return {
      canonical_ceo_total: ceoItems.length,
      canonical_ops_total: opsItems.length,
      formal_approvals_pending: formalApprovalsPending,
      duplicates_collapsed: duplicatesCollapsed,
      linked_resolved_excluded: linkedResolvedExcluded,
      raw_total: openItems.length,
      decisions_revision: decisionsRevision,
      ceo_items: ceoItems,
      ops_items: opsItems,
    };
  }

  function getCanonicalSummary(): CanonicalDecisionsSummary {
    const openItems = collectAllDecisionItems("open");
    return summarizeCanonicalOpenItems(openItems);
  }

  function listDecisions(searchParams: URLSearchParams) {
    const rawStatus = (searchParams.get("status") ?? "open").trim().toLowerCase();
    const statusScope: "open" | "resolved" | "expired" | "all" =
      rawStatus === "resolved" || rawStatus === "expired" || rawStatus === "all" ? rawStatus : "open";
    const kindFilter = (searchParams.get("kind") ?? "all").trim().toLowerCase();
    const laneFilter = (searchParams.get("lane") ?? "all").trim().toLowerCase();
    const q = (searchParams.get("q") ?? "").trim().toLowerCase();
    const roomIdFilter = (searchParams.get("room_id") ?? "").trim();
    const sortKey = (searchParams.get("sort") ?? "priority").trim().toLowerCase();
    const canonicalParam = searchParams.get("canonical") === "1";
    const dedup = searchParams.get("dedup") === "1" || canonicalParam;
    const rawExcludeLinked = searchParams.get("exclude_linked_resolved");
    const excludeLinkedResolved = rawExcludeLinked !== null
      ? (rawExcludeLinked === "1" || rawExcludeLinked.trim().toLowerCase() === "true")
      : dedup;
    const rawLimit = Number(searchParams.get("limit") ?? "25");
    const limit = Number.isInteger(rawLimit) && rawLimit > 0 ? Math.min(rawLimit, 100) : 25;
    const rawOffset = Number(searchParams.get("offset") ?? "0");
    const offset = Number.isInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0;

    const snapshotAtIso = now().toISOString();
    let allItems = collectAllDecisionItems(statusScope);
    const canonicalSummary = statusScope === "open"
      ? summarizeCanonicalOpenItems(allItems)
      : getCanonicalSummary();

    if (statusScope === "expired") {
      allItems = allItems.filter((item) => item.is_expired);
    }

    let rawCeoDecisionTotal = 0;
    let rawOpsIssueTotal = 0;
    const countsByKind: Record<string, number> = {
      approval: 0,
      person_question: 0,
      org_case: 0,
      incident: 0,
      task_review: 0,
      business_review: 0,
      bot_degraded: 0,
    };
    const flagsSummary = {
      expired: 0,
      cross_duplicate: 0,
      duplicate_title: 0,
      missing_options: 0,
      missing_anchor: 0,
      already_resolved_hint: 0,
      linked_resolved: 0,
    };
    for (const item of allItems) {
      if (item.owner_lane === "ceo_decision") rawCeoDecisionTotal += 1;
      else rawOpsIssueTotal += 1;
      countsByKind[item.source_kind] = (countsByKind[item.source_kind] ?? 0) + 1;
      if (item.is_expired) flagsSummary.expired += 1;
      if (item.duplicate_of_id) flagsSummary.cross_duplicate += 1;
      if (item.duplicate_title_ids.length > 0) flagsSummary.duplicate_title += 1;
      if (item.source_kind === "person_question" && item.options_count === 0) flagsSummary.missing_options += 1;
      if (item.anchor_status === "none") flagsSummary.missing_anchor += 1;
      if (item.already_resolved_hint) flagsSummary.already_resolved_hint += 1;
      if (item.linked_resolved) flagsSummary.linked_resolved += 1;
    }

    let filtered = allItems;
    if (laneFilter === "ceo" || laneFilter === "ceo_decision") {
      filtered = filtered.filter((item) => item.owner_lane === "ceo_decision");
    } else if (laneFilter === "ops" || laneFilter === "ops_issue") {
      filtered = filtered.filter((item) => item.owner_lane === "ops_issue");
    }
    if (kindFilter && kindFilter !== "all") {
      filtered = filtered.filter((item) => item.source_kind === kindFilter);
    }
    if (dedup) {
      filtered = filtered.filter((item) => !item.duplicate_of_id);
    }
    if (excludeLinkedResolved) {
      filtered = filtered.filter((item) => !item.linked_resolved);
    }
    if (roomIdFilter) {
      // Strictly match verified room links only (re_brief room_id, source_room_id, linked_task room_id, shown_message_id room_id).
      // NEVER use blind direct:<bot> fallback for anchorless legacy rows!
      const verifiedRoomIds = new Set<string>();
      const rebriefRows = safeQueryAll<{ decision_id: string; outcome_json: string }>(
        "SELECT decision_id, outcome_json FROM ceo_decision_actions WHERE hub_id = ? AND action IN ('re_brief', 'request_clarification')",
        [hubId],
      );
      for (const r of rebriefRows) {
        try {
          const parsed = JSON.parse(r.outcome_json) as { room_id?: unknown };
          if (typeof parsed.room_id === "string" && parsed.room_id.trim() === roomIdFilter) {
            verifiedRoomIds.add(r.decision_id);
          }
        } catch { /* ignore */ }
      }
      const pqRoomRows = safeQueryAll<{ id: number }>(
        `SELECT pq.id
           FROM person_questions pq
           LEFT JOIN tasks t ON t.id = pq.task_id
           LEFT JOIN messages sm ON sm.id = pq.shown_message_id
           LEFT JOIN messages srcm ON srcm.id = pq.source_message_id
           LEFT JOIN human_approvals ap ON ap.id = pq.approval_id
          WHERE pq.hub_id = ?
            AND (pq.source_room_id = ? OR t.room_id = ? OR sm.room_id = ? OR srcm.room_id = ? OR ap.source_room_id = ?)`,
        [hubId, roomIdFilter, roomIdFilter, roomIdFilter, roomIdFilter, roomIdFilter],
      );
      for (const r of pqRoomRows) verifiedRoomIds.add(`question:${r.id}`);
      const apRoomRows = safeQueryAll<{ id: number }>(
        `SELECT ap.id
           FROM human_approvals ap
           LEFT JOIN messages sm ON sm.id = COALESCE(ap.source_message_id, ap.relay_message_id)
          WHERE ap.source_room_id = ? OR sm.room_id = ?`,
        [roomIdFilter, roomIdFilter],
      );
      for (const r of apRoomRows) verifiedRoomIds.add(`approval:${r.id}`);
      const ocRoomRows = safeQueryAll<{ key: string }>(
        `SELECT oc.key
           FROM org_review_cases oc
           LEFT JOIN messages m ON m.id = oc.message_id
          WHERE oc.key = ? OR m.room_id = ?`,
        [`room:${roomIdFilter}`, roomIdFilter],
      );
      for (const r of ocRoomRows) verifiedRoomIds.add(`org_case:${r.key}`);
      const tkRoomRows = safeQueryAll<{ id: number }>(
        `SELECT id FROM tasks WHERE room_id = ? OR source_room_id = ?`,
        [roomIdFilter, roomIdFilter],
      );
      for (const r of tkRoomRows) verifiedRoomIds.add(`task_review:${r.id}`);
      filtered = filtered.filter((item) => verifiedRoomIds.has(item.id));
    }
    if (q) {
      filtered = filtered.filter((item) => {
        const hay = [
          item.id,
          item.title,
          item.question,
          item.situation_preview,
          item.requester_label ?? "",
          item.category_label,
        ].join(" ").toLowerCase();
        return hay.includes(q);
      });
    }

    filtered.sort((a, b) => {
      if (sortKey === "due") {
        if (a.due_at && b.due_at) return a.due_at.localeCompare(b.due_at);
        if (a.due_at) return -1;
        if (b.due_at) return 1;
        return a.severity_rank - b.severity_rank || a.id.localeCompare(b.id);
      }
      if (sortKey === "newest") {
        return String(b.created_at || "").localeCompare(String(a.created_at || "")) || a.id.localeCompare(b.id);
      }
      if (sortKey === "oldest") {
        return String(a.created_at || "").localeCompare(String(b.created_at || "")) || a.id.localeCompare(b.id);
      }
      return compareDecisionPriority(a, b);
    });

    const pageItems = filtered.slice(offset, offset + limit);
    const ceoDecisionTotal = (statusScope === "open" && dedup)
      ? canonicalSummary.canonical_ceo_total
      : rawCeoDecisionTotal;
    const opsIssueTotal = (statusScope === "open" && dedup)
      ? canonicalSummary.canonical_ops_total
      : rawOpsIssueTotal;

    return {
      ok: true,
      snapshot_at_iso: snapshotAtIso,
      status: statusScope,
      lane: laneFilter || "all",
      kind: kindFilter || "all",
      dedup,
      exclude_linked_resolved: excludeLinkedResolved,
      total: allItems.length,
      raw_total: canonicalSummary.raw_total,
      canonical_ceo_total: canonicalSummary.canonical_ceo_total,
      canonical_ops_total: canonicalSummary.canonical_ops_total,
      formal_approvals_pending: canonicalSummary.formal_approvals_pending,
      duplicates_collapsed: canonicalSummary.duplicates_collapsed,
      linked_resolved_excluded: canonicalSummary.linked_resolved_excluded,
      decisions_revision: canonicalSummary.decisions_revision,
      ceo_decision_total: ceoDecisionTotal,
      ops_issue_total: opsIssueTotal,
      filtered_total: filtered.length,
      counts_by_kind: countsByKind,
      flags_summary: flagsSummary,
      limit,
      offset,
      has_more: offset + pageItems.length < filtered.length,
      items: pageItems,
    };
  }

  function loadActionHistoryAndRebrief(canonicalId: string, cardSnapshotAt?: string | null) {
    const rows = safeQueryAll<{
      action: string;
      actor_id: string;
      outcome_json: string;
      created_at: string;
    }>(
      `SELECT action, actor_id, outcome_json, created_at
         FROM ceo_decision_actions
        WHERE hub_id = ? AND decision_id = ?
        ORDER BY created_at DESC LIMIT 10`,
      [hubId, canonicalId],
    );
    const history = rows.map((r) => {
      let parsed: Record<string, unknown> = {};
      try { parsed = JSON.parse(r.outcome_json); } catch { /* ignore */ }
      return {
        action: r.action,
        actor_id: r.actor_id || "operator",
        created_at: r.created_at,
        outcome: typeof parsed.outcome === "string" ? parsed.outcome : (typeof parsed.status === "string" ? parsed.status : r.action),
        request_message_id: typeof parsed.request_message_id === "number" ? parsed.request_message_id : null,
        room_id: typeof parsed.room_id === "string" ? parsed.room_id : null,
      };
    });

    const latestRebrief = rows.find((r) => r.action === "re_brief");
    if (!latestRebrief) {
      return { action_history: history, re_brief_status: { status: "none" as const, is_decision_or_closure: false } };
    }
    let rb: Record<string, unknown> = {};
    try { rb = JSON.parse(latestRebrief.outcome_json); } catch { /* ignore */ }
    const reqMsgId = typeof rb.request_message_id === "number" ? rb.request_message_id : null;
    const roomId = typeof rb.room_id === "string" ? rb.room_id : null;
    const targetBotId = typeof rb.target_bot_id === "string" ? rb.target_bot_id : null;

    // Require strict correlation for the LATEST re-briefing request (reqMsgId):
    // 1) Primary: explicit reply_to_id === reqMsgId in the EXACT room_id from the EXACT target_bot_id.
    // 2) Strict fallback (ONLY when reply_to_id IS NULL): explicit whole-token reference to BOTH
    //    canonicalId (e.g. `question:12`) AND the current request-message ID (`#<reqMsgId>` / `req:<reqMsgId>`).
    //    NEVER match if reply_to_id points to an older/different message, and NEVER match plain canonicalId mention alone!
    let reply: MessageRow | null = null;
    if (reqMsgId && roomId && targetBotId) {
      reply = safeQueryGet<MessageRow>(
        `SELECT id, room_id, from_id, from_alias, text, sent_at
           FROM messages
          WHERE reply_to_id = ? AND room_id = ? AND from_id = ?
          ORDER BY id DESC LIMIT 1`,
        [reqMsgId, roomId, targetBotId],
      );
      if (!reply) {
        const candidates = safeQueryAll<MessageRow>(
          `SELECT id, room_id, from_id, from_alias, text, sent_at
             FROM messages
            WHERE room_id = ? AND id > ? AND from_id = ? AND reply_to_id IS NULL
              AND instr(COALESCE(text, ''), ?) > 0
            ORDER BY id DESC LIMIT 10`,
          [roomId, reqMsgId, targetBotId, canonicalId],
        );
        const escaped = canonicalId.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const exactRefRe = new RegExp(`(?:^|[^A-Za-z0-9_:])${escaped}(?:[^A-Za-z0-9_:]|$)`);
        const exactReqRe = new RegExp(`(?:^|[^A-Za-z0-9_])(?:#|req:)${reqMsgId}(?:[^0-9]|$)`, "i");
        reply = candidates.find((c) => {
          const txt = String(c.text || "");
          return exactRefRe.test(txt) && exactReqRe.test(txt);
        }) ?? null;
      }
    }
    if (reply) {
      const snapMs = cardSnapshotAt ? Date.parse(cardSnapshotAt) : NaN;
      const repMs = reply.sent_at ? Date.parse(reply.sent_at) : NaN;
      const stalePossible = Number.isFinite(snapMs) && Number.isFinite(repMs) ? repMs > snapMs : true;
      return {
        action_history: history,
        re_brief_status: {
          status: "replied" as const,
          is_decision_or_closure: false,
          stale_context_possible: stalePossible,
          card_snapshot_at: cardSnapshotAt || null,
          request_message_id: reqMsgId,
          room_id: reply.room_id || roomId,
          target_bot_id: targetBotId,
          requested_at: latestRebrief.created_at,
          reply_message_id: reply.id,
          reply_sent_at: reply.sent_at,
          reply_from: reply.from_alias || (reply.from_id ? deps.peerLabel(reply.from_id) : targetBotId),
          reply_preview: String(reply.text || "").slice(0, 400),
          notice: "재브리핑은 최신 근거 수집이며 결정·종결이 아닙니다. 기존 카드의 마감·자격·상태와 달라진 점을 확인한 뒤 직접 확정 또는 취소하세요.",
        },
      };
    }
    return {
      action_history: history,
      re_brief_status: {
        status: "pending_reply" as const,
        is_decision_or_closure: false,
        stale_context_possible: false,
        card_snapshot_at: cardSnapshotAt || null,
        request_message_id: reqMsgId,
        room_id: roomId,
        target_bot_id: targetBotId,
        requested_at: latestRebrief.created_at,
        reply_message_id: null,
      },
    };
  }

  function getDecisionDetailRaw(rawDecisionId: string): { status: number; body: Record<string, unknown> } {
    const parsed = parseDecisionCompositeId(rawDecisionId);
    if (!parsed) {
      return { status: 400, body: { ok: false, error: "invalid_decision_id" } };
    }
    const nowMs = now().getTime();

    if (parsed.kind === "person_question") {
      const qid = Number(parsed.sourceId);
      if (!Number.isInteger(qid) || qid <= 0) {
        return { status: 400, body: { ok: false, error: "invalid_question_id" } };
      }
      const q = safeQueryGet<PersonQuestionFullRow>(
        "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
        [hubId, qid],
      );
      if (!q) return { status: 404, body: { ok: false, error: "decision_not_found" } };

      const linkedTask = loadLinkedTask(q.task_id);
      const linkedApproval = loadLinkedApproval(q.approval_id);
      const linkedLedger = loadLinkedLedgerForQuestion(q);
      const options = parseOptionsJson(q.options_json);
      const dueMs = parseDueMs(q.due_at);
      const isExpired = q.state === "expired" || Boolean(dueMs !== null && dueMs < nowMs);
      const isOpen = q.state === "new" || q.state === "open";
      const anchor = resolvePersonQuestionAnchor(q, linkedTask, linkedApproval);

      const sameTitleRows = safeQueryAll<{ id: number; state: string }>(
        "SELECT id, state FROM person_questions WHERE hub_id = ? AND id != ? AND LOWER(TRIM(title)) = LOWER(TRIM(?)) ORDER BY id ASC",
        [hubId, q.id, q.title],
      );

      const missingFields: string[] = [];
      if (!String(q.situation || "").trim() && !String(q.raised || "").trim()) missingFields.push("상황 설명");
      if (options.length === 0) missingFields.push("선택지");
      if (anchor.status === "none") missingFields.push("원본 대화 연결 근거");

      let alreadyResolvedHint: string | null = null;
      if (isOpen && linkedTask && (linkedTask.status === "done" || linkedTask.status === "cancelled")) {
        alreadyResolvedHint = `연결 업무 #${linkedTask.id}이(가) 이미 '${linkedTask.status}' 상태입니다.`;
      } else if (isOpen && linkedApproval && linkedApproval.status !== "pending") {
        alreadyResolvedHint = `연결 승인 #${linkedApproval.id}이(가) 이미 '${linkedApproval.status}' 처리되었습니다.`;
      }

      const externalApp = isExternalApplicationContext([q.title, q.question, q.situation, q.raised, linkedTask?.title, linkedTask?.description]);
      const verifiedFacts: Array<{ label: string; value: string; confirmed: boolean }> = [
        { label: "출처", value: `${q.source} (${q.key})`, confirmed: true },
        { label: "요청 봇", value: q.bot_id ? `${deps.peerLabel(q.bot_id)} (${q.bot_id})` : "미확인 (요청 봇 미지정)", confirmed: Boolean(q.bot_id) },
        { label: "카드 생성 시각", value: q.created_at || "미확인", confirmed: Boolean(q.created_at) },
        { label: externalApp ? "내부 결정 기한 (카드 기록)" : "결정 기한 (카드 기록)", value: q.due_at ? (isExpired ? `${q.due_at} (기한 만료)` : q.due_at) : "미확인 (기한 미지정)", confirmed: Boolean(q.due_at) },
        ...(externalApp ? [{ label: "외부 공고 공식 마감", value: "미확인 (원본 공고·최신 재브리핑 대조 필요 — 카드 기록과 다를 수 있음)", confirmed: false }] : []),
        { label: "브리핑 노출 횟수", value: `${q.shown_count}회${q.last_shown_at ? ` (최근 ${q.last_shown_at})` : ""}`, confirmed: true },
        { label: externalApp ? "비용 · 자격 · 조건 · 영향" : "비용 · 조건 · 영향", value: "미확인 (원본 기록에 구조화된 조건·영향 정보 없음)", confirmed: false },
      ];
      if (linkedTask) {
        verifiedFacts.push({
          label: "연결 업무",
          value: `#${linkedTask.id} ${linkedTask.title} (${linkedTask.status})`,
          confirmed: true,
        });
      }
      if (linkedLedger) {
        verifiedFacts.push({
          label: "연결 원장",
          value: `#${linkedLedger.id} ${linkedLedger.topic} (${linkedLedger.status})`,
          confirmed: true,
        });
      }
      if (linkedApproval) {
        verifiedFacts.push({
          label: "연결 공식 승인 카드",
          value: `#${linkedApproval.id} ${linkedApproval.title} (${linkedApproval.status})`,
          confirmed: true,
        });
      }

      const canDecide = isOpen && !isExpired;
      let readOnlyReason: string | null = null;
      if (!isOpen) {
        readOnlyReason = `이미 '${q.state}' 상태로 종료된 질문입니다.${q.outcome ? ` 결과: ${q.outcome}` : ""}`;
      } else if (isExpired) {
        readOnlyReason = `마감 기한(${q.due_at})이 지나 만료된 질문입니다. 필요 시 담당 봇에게 최신 상황 보완을 요청하세요.`;
      }

      return {
        status: 200,
        body: {
          ok: true,
          id: `question:${q.id}`,
          source_kind: "person_question",
          source_id: q.id,
          category_label: "대표 확인 필요",
          what_and_why: {
            title: q.title || q.question || `확인 질문 #${q.id}`,
            question: q.question || "",
            situation: q.situation || "",
            raised: q.raised || "",
            source: q.source,
            source_key: q.key,
            requester: {
              id: q.bot_id || null,
              label: q.bot_id ? deps.peerLabel(q.bot_id) : "허브봇",
            },
            created_at: q.created_at || null,
            due_at: q.due_at || null,
            is_expired: isExpired,
            linked_task: linkedTask ? {
              id: linkedTask.id,
              title: linkedTask.title,
              status: linkedTask.status,
              due_at: linkedTask.due_at,
              room_id: linkedTask.room_id,
              description: linkedTask.description || "",
            } : null,
            linked_ledger: linkedLedger ? {
              id: linkedLedger.id,
              topic: linkedLedger.topic,
              status: linkedLedger.status,
              summary: linkedLedger.summary,
              next_action: linkedLedger.next_action,
              updated_at: linkedLedger.updated_at,
            } : null,
            linked_approval: linkedApproval ? {
              id: linkedApproval.id,
              title: linkedApproval.title,
              status: linkedApproval.status,
              revision: linkedApproval.revision,
              options: parseOptionsJson(linkedApproval.options_json),
              selected_option: linkedApproval.selected_option,
              decision_note: linkedApproval.decision_note,
            } : null,
          },
          facts_and_impact: {
            facts: verifiedFacts,
            card_snapshot_at: q.created_at || null,
            deadlines: {
              internal_decision_due_at: q.due_at || null,
              external_deadline_applicable: externalApp,
              external_notice_deadline_at: null,
              external_deadline_verified: false,
            },
            already_resolved_hint: alreadyResolvedHint,
            duplicate_title_items: sameTitleRows.map((r) => ({ id: `question:${r.id}`, state: r.state })),
            follows_question_id: q.follows ? `question:${q.follows}` : null,
          },
          options_and_recommendation: {
            options,
            recommend: q.recommend || "",
            reason: q.reason || "",
            needs_clarification: options.length === 0 || (!String(q.situation || "").trim() && !String(q.raised || "").trim()),
            missing_fields: missingFields,
          },
          source_anchor: anchor,
          fence: {
            state: q.state,
            revision_token: revisionForQuestion(q),
            can_decide: canDecide,
            can_defer: isOpen,
            can_request_clarification: true,
            read_only_reason: readOnlyReason,
            outcome: q.outcome || null,
            closed_at: q.closed_at || null,
            official_approval_endpoint: linkedApproval && linkedApproval.status === "pending"
              ? `/api/approvals/${linkedApproval.id}/decide`
              : null,
          },
        },
      };
    }

    if (parsed.kind === "approval") {
      const aid = Number(parsed.sourceId);
      const ap = Number.isInteger(aid) && aid > 0 ? loadLinkedApproval(aid) : null;
      if (!ap) return { status: 404, body: { ok: false, error: "decision_not_found" } };
      const options = parseOptionsJson(ap.options_json);
      const anchor = resolveApprovalAnchor(ap);
      const isOpen = ap.status === "pending";
      return {
        status: 200,
        body: {
          ok: true,
          id: `approval:${ap.id}`,
          source_kind: "approval",
          source_id: ap.id,
          category_label: "승인 대기",
          what_and_why: {
            title: ap.title,
            question: ap.title,
            situation: ap.summary || "",
            raised: ap.summary || "",
            source: "approval",
            source_key: `approval:${ap.id}`,
            requester: {
              id: ap.requester_id || null,
              label: ap.requester_alias || (ap.requester_id ? deps.peerLabel(ap.requester_id) : "봇"),
            },
            created_at: ap.created_at || null,
            due_at: null,
            is_expired: false,
            linked_task: null,
            linked_ledger: null,
            linked_approval: {
              id: ap.id,
              title: ap.title,
              status: ap.status,
              revision: ap.revision,
              options,
              selected_option: ap.selected_option,
              decision_note: ap.decision_note,
            },
          },
          facts_and_impact: {
            facts: [
              { label: "승인 번호", value: `#${ap.id} (revision ${ap.revision})`, confirmed: true },
              { label: "상태", value: ap.status, confirmed: true },
              { label: "요청자", value: ap.requester_alias || ap.requester_id || "미확인", confirmed: Boolean(ap.requester_id) },
              { label: "생성 시각", value: ap.created_at || "미확인", confirmed: Boolean(ap.created_at) },
              { label: "비용 · 조건 · 영향", value: "미확인 (승인 본문 요약 참조)", confirmed: false },
            ],
            already_resolved_hint: null,
            duplicate_title_items: [],
            follows_question_id: ap.replaced_by ? `approval:${ap.replaced_by}` : null,
          },
          options_and_recommendation: {
            options,
            recommend: "",
            reason: "",
            needs_clarification: !String(ap.summary || "").trim(),
            missing_fields: !String(ap.summary || "").trim() ? ["상황 설명"] : [],
          },
          source_anchor: anchor,
          fence: {
            state: ap.status,
            revision_token: hashRevision(["ap", ap.id, ap.revision, ap.status, ap.selected_option]),
            approval_revision: ap.revision,
            can_decide: isOpen,
            can_defer: false,
            can_request_clarification: true,
            read_only_reason: isOpen ? null : `이미 '${ap.status}' 처리된 승인 카드입니다.`,
            outcome: ap.selected_option || ap.decision_note || null,
            closed_at: ap.decided_at || null,
            official_approval_endpoint: `/api/approvals/${ap.id}/decide`,
          },
        },
      };
    }

    if (parsed.kind === "org_case") {
      const oc = safeQueryGet<OrgCaseFullRow>("SELECT * FROM org_review_cases WHERE key = ?", [parsed.sourceId]);
      if (!oc) return { status: 404, body: { ok: false, error: "decision_not_found" } };
      const anchor = resolveOrgCaseAnchor(oc);
      const isOpen = oc.state === "problem" || oc.state === "person";
      const pqDup = safeQueryGet<{ id: number; state: string }>(
        "SELECT id, state FROM person_questions WHERE hub_id = ? AND key IN (?, ?) ORDER BY (state IN ('new', 'open')) DESC, id DESC LIMIT 1",
        [hubId, `queue:org-review:case:${oc.key}`, `queue:org-review:${oc.key}`],
      );
      return {
        status: 200,
        body: {
          ok: true,
          id: `org_case:${oc.key}`,
          source_kind: "org_case",
          source_id: oc.key,
          category_label: oc.decision ? "조직 결정 필요" : "조직 이슈",
          what_and_why: {
            title: oc.title || oc.key,
            question: oc.done_when || oc.cause || "",
            situation: oc.summary || "",
            raised: oc.cause || "",
            source: "org_review",
            source_key: oc.key,
            requester: {
              id: oc.bot_id || null,
              label: oc.bot_id ? deps.peerLabel(oc.bot_id) : "조직 점검",
            },
            created_at: oc.opened_at || null,
            due_at: null,
            is_expired: false,
            linked_task: oc.key.startsWith("task:") ? loadLinkedTask(Number(oc.key.slice("task:".length)) || null) : null,
            linked_ledger: null,
            linked_approval: oc.key.startsWith("approval:") ? loadLinkedApproval(Number(oc.key.slice("approval:".length)) || null) : null,
          },
          facts_and_impact: {
            facts: [
              { label: "케이스 키", value: oc.key, confirmed: true },
              { label: "영역 / 상태", value: `${oc.area} / ${oc.state}`, confirmed: true },
              { label: "원인", value: oc.cause || "미확인", confirmed: Boolean(oc.cause) },
              { label: "완료 기준", value: oc.done_when || "미확인", confirmed: Boolean(oc.done_when) },
              { label: "발생 시각", value: oc.opened_at || "미확인", confirmed: Boolean(oc.opened_at) },
              { label: "비용 · 조건 · 영향", value: "미확인 (원본 조직 점검 기록에 비용 정보 없음)", confirmed: false },
            ],
            already_resolved_hint: pqDup ? `동일 건이 대표 확인 질문 #${pqDup.id} (${pqDup.state})에도 등록되어 있습니다.` : null,
            duplicate_title_items: pqDup ? [{ id: `question:${pqDup.id}`, state: pqDup.state }] : [],
            follows_question_id: null,
          },
          options_and_recommendation: {
            options: [],
            recommend: "",
            reason: "",
            needs_clarification: true,
            missing_fields: anchor.status === "none" ? ["선택지", "원본 대화 연결 근거"] : ["선택지"],
          },
          source_anchor: anchor,
          fence: {
            state: oc.state,
            revision_token: revisionForOrgCase(oc),
            can_decide: isOpen,
            can_defer: false,
            can_request_clarification: true,
            read_only_reason: isOpen ? null : `이미 '${oc.state}' 상태로 정리된 조직 케이스입니다.`,
            outcome: oc.state === "cancelled" ? "취소(불필요)" : oc.state === "closed" ? "종결됨" : (oc.fixed_at ? `정리됨 (${oc.fixed_at})` : null),
            closed_at: oc.fixed_at || null,
            official_approval_endpoint: null,
          },
        },
      };
    }

    if (parsed.kind === "incident") {
      const inc = safeQueryGet<IncidentFullRow>(
        "SELECT target_key, title, state, opened_at, opened_by, resolved_at FROM hub_open_incidents WHERE target_key = ?",
        [parsed.sourceId],
      );
      if (!inc) return { status: 404, body: { ok: false, error: "decision_not_found" } };
      const isOpen = inc.state === "open";
      const targetBot = (inc.opened_by && deps.isValidBot(inc.opened_by)) ? inc.opened_by : deps.hubBotId;
      return {
        status: 200,
        body: {
          ok: true,
          id: `incident:${inc.target_key}`,
          source_kind: "incident",
          source_id: inc.target_key,
          category_label: "운영 장애",
          what_and_why: {
            title: inc.title || inc.target_key,
            question: "운영 장애가 현재도 지속 중인지 확인하거나 해소 처리할 수 있습니다.",
            situation: `감지 시각: ${inc.opened_at} · 보고: ${inc.opened_by || "hubbot"}`,
            raised: inc.title || inc.target_key,
            source: "incident",
            source_key: inc.target_key,
            requester: {
              id: inc.opened_by || null,
              label: inc.opened_by ? deps.peerLabel(inc.opened_by) : "허브봇",
            },
            created_at: inc.opened_at || null,
            due_at: null,
            is_expired: false,
            linked_task: null,
            linked_ledger: null,
            linked_approval: null,
          },
          facts_and_impact: {
            facts: [
              { label: "대상 키", value: inc.target_key, confirmed: true },
              { label: "상태", value: inc.state, confirmed: true },
              { label: "감지 시각", value: inc.opened_at || "미확인", confirmed: Boolean(inc.opened_at) },
              { label: "현재 복구 여부", value: "미확인 (최신 상태 확인 필요)", confirmed: false },
            ],
            already_resolved_hint: null,
            duplicate_title_items: [],
            follows_question_id: null,
          },
          options_and_recommendation: {
            options: [],
            recommend: "",
            reason: "",
            needs_clarification: true,
            missing_fields: ["최신 복구 여부", "원본 대화 연결 근거"],
          },
          source_anchor: {
            status: "none",
            room_id: null,
            message_id: null,
            sent_at: null,
            shared_briefing: false,
            shared_question_ids: [],
            question_id: null,
            context_messages: [],
            reason: "운영 장애 레코드에 원본 메시지 연결 근거가 없습니다.",
            can_request_bot_clarification: true,
            target_bot_id: targetBot,
          },
          fence: {
            state: inc.state,
            revision_token: revisionForIncident(inc),
            can_decide: isOpen,
            can_defer: false,
            can_request_clarification: true,
            read_only_reason: isOpen ? null : (inc.state === "dismissed" ? "이미 'dismissed' 상태로 취소·제외된 장애입니다." : `이미 '${inc.state}' 상태인 장애입니다.`),
            outcome: inc.state === "dismissed" ? "취소·제외 처리됨" : (inc.resolved_at ? `해소됨 (${inc.resolved_at})` : null),
            closed_at: inc.resolved_at || null,
            official_approval_endpoint: null,
          },
        },
      };
    }

    if (parsed.kind === "task_review") {
      const tid = parsePositiveIntId(parsed.sourceId);
      if (!tid) {
        return { status: 400, body: { ok: false, error: "invalid_task_id" } };
      }
      const tk = safeQueryGet<TaskFullRow>("SELECT * FROM tasks WHERE id = ?", [tid]);
      if (!tk) return { status: 404, body: { ok: false, error: "decision_not_found" } };

      const assignees = parseAssigneesJson(tk.assignees_json);
      const firstAssignee = assignees[0] ?? null;
      const updates = parseTaskUpdatesJson(tk.updates_json);
      const latestNoteEntry = [...updates].reverse().find((u) => String(u.text || "").trim());
      const latestUpdateText = String(tk.latest_update || "").trim()
        || String(latestNoteEntry?.text || "").trim()
        || "";
      const linkedLedger = safeQueryGet<LedgerRow>(
        `SELECT id, bot_id, topic_key, topic, status, summary, next_action, task_id, created_at, updated_at
           FROM shared_states
          WHERE task_id = ?
          ORDER BY id DESC LIMIT 1`,
        [tk.id],
      );
      const linkedQuestion = safeQueryGet<{ id: number; state: string }>(
        "SELECT id, state FROM person_questions WHERE hub_id = ? AND task_id = ? ORDER BY (state IN ('new', 'open')) DESC, id DESC LIMIT 1",
        [hubId, tk.id],
      );
      const dueMs = parseDueMs(tk.due_at);
      const isExpired = Boolean(dueMs !== null && dueMs < nowMs);
      const isReview = tk.status === "review";
      const anchor = resolveTaskReviewAnchor(tk, assignees);

      const descText = String(tk.description || "").trim();
      const situationText = latestUpdateText
        || descText
        || "담당 봇이 업무를 완료 검토 단계로 넘기고 대표님의 최종 확인을 기다리고 있습니다.";
      const raisedText = descText || latestUpdateText;

      const missingFields: string[] = [];
      if (!latestUpdateText && !descText) missingFields.push("완료 보고·설명");
      if (anchor.status === "none") missingFields.push("원본 대화 연결 근거");

      const verifiedFacts: Array<{ label: string; value: string; confirmed: boolean }> = [
        { label: "업무 번호", value: `#${tk.id}`, confirmed: true },
        { label: "현재 상태", value: tk.status, confirmed: true },
        {
          label: "담당 봇",
          value: assignees.length > 0
            ? assignees.map((id) => `${deps.peerLabel(id)} (${id})`).join(", ")
            : "미확인 (담당자 미지정)",
          confirmed: assignees.length > 0,
        },
        { label: "생성 시각", value: tk.created_at || "미확인", confirmed: Boolean(tk.created_at) },
        { label: "최근 갱신 시각", value: tk.updated_at || "미확인", confirmed: Boolean(tk.updated_at) },
        {
          label: "마감 기한",
          value: tk.due_at ? (isExpired ? `${tk.due_at} (기한 경과)` : tk.due_at) : "미지정",
          confirmed: Boolean(tk.due_at),
        },
        {
          label: "최근 보고 · 업데이트",
          value: latestUpdateText || "미확인 (최근 진행 보고 없음)",
          confirmed: Boolean(latestUpdateText),
        },
      ];
      if (tk.completed_at) {
        verifiedFacts.push({ label: "완료 시각", value: tk.completed_at, confirmed: true });
      }
      if (tk.status_changed_at) {
        verifiedFacts.push({
          label: "상태 변경",
          value: `${tk.status_changed_at}${tk.status_changed_by ? ` (${deps.peerLabel(tk.status_changed_by)})` : ""}`,
          confirmed: true,
        });
      }
      if (linkedLedger) {
        verifiedFacts.push({
          label: "연결 원장",
          value: `#${linkedLedger.id} ${linkedLedger.topic} (${linkedLedger.status})`,
          confirmed: true,
        });
      }

      let readOnlyReason: string | null = null;
      if (!isReview) {
        if (tk.status === "done") {
          readOnlyReason = `이미 완료('done') 승인된 업무입니다.${tk.completed_at ? ` 완료 시각: ${tk.completed_at}` : ""}`;
        } else if (tk.status === "in_progress") {
          readOnlyReason = "현재 진행 중('in_progress') 상태로 반려·재개된 업무입니다.";
        } else {
          readOnlyReason = `현재 '${tk.status}' 상태이므로 완료 검토 대상이 아닙니다.`;
        }
      }
      const outcome = tk.status === "done"
        ? `완료 승인됨${tk.completed_at ? ` (${tk.completed_at})` : ""}`
        : tk.status === "in_progress"
          ? "진행 중으로 반려됨"
          : null;

      return {
        status: 200,
        body: {
          ok: true,
          id: `task_review:${tk.id}`,
          source_kind: "task_review",
          source_id: tk.id,
          category_label: "완료 검토",
          what_and_why: {
            title: tk.title || `업무 #${tk.id}`,
            question: "이 업무의 완료를 승인할까요, 아니면 진행 중으로 반려할까요?",
            situation: situationText,
            raised: raisedText,
            source: "task",
            source_key: `task:${tk.id}`,
            requester: {
              id: firstAssignee,
              label: firstAssignee ? deps.peerLabel(firstAssignee) : "허브봇",
            },
            created_at: tk.created_at || null,
            due_at: tk.due_at || null,
            is_expired: isExpired,
            linked_task: {
              id: tk.id,
              title: tk.title,
              status: tk.status,
              due_at: tk.due_at || null,
              room_id: tk.room_id || null,
              description: descText,
              latest_update: latestUpdateText,
              assignees,
              updates: updates.slice(-10).map((u) => ({
                at: String(u.at || ""),
                by: String(u.by || ""),
                by_label: u.by ? deps.peerLabel(String(u.by)) : "",
                kind: String(u.kind || "note"),
                text: String(u.text || ""),
              })),
            },
            linked_ledger: linkedLedger ? {
              id: linkedLedger.id,
              topic: linkedLedger.topic,
              status: linkedLedger.status,
              summary: linkedLedger.summary,
              next_action: linkedLedger.next_action,
              updated_at: linkedLedger.updated_at,
            } : null,
            linked_approval: null,
          },
          facts_and_impact: {
            facts: verifiedFacts,
            card_snapshot_at: tk.updated_at || tk.created_at || null,
            already_resolved_hint: linkedQuestion && (linkedQuestion.state === "new" || linkedQuestion.state === "open")
              ? `연결 대표 확인 질문 #${linkedQuestion.id} (${linkedQuestion.state})도 함께 열려 있습니다.`
              : null,
            duplicate_title_items: linkedQuestion
              ? [{ id: `question:${linkedQuestion.id}`, state: linkedQuestion.state }]
              : [],
            follows_question_id: null,
          },
          options_and_recommendation: {
            options: [],
            recommend: "",
            reason: "",
            available_actions: isReview
              ? ["approve_task_review", "reopen_task", "request_clarification", "re_brief"]
              : ["request_clarification", "re_brief"],
            needs_clarification: missingFields.length > 0,
            missing_fields: missingFields,
          },
          source_anchor: anchor,
          fence: {
            state: tk.status,
            revision_token: revisionForTaskReview(tk),
            can_decide: isReview,
            can_defer: false,
            can_request_clarification: true,
            read_only_reason: readOnlyReason,
            outcome,
            closed_at: tk.completed_at || null,
            official_approval_endpoint: null,
          },
        },
      };
    }

    return { status: 404, body: { ok: false, error: "decision_not_found" } };
  }

  function getDecisionDetail(rawDecisionId: string): { status: number; body: Record<string, unknown> } {
    const res = getDecisionDetailRaw(rawDecisionId);
    if (res.status === 200 && typeof res.body.id === "string") {
      const what = res.body.what_and_why as { created_at?: string | null } | undefined;
      const extra = loadActionHistoryAndRebrief(res.body.id, what?.created_at ?? null);
      return {
        status: 200,
        body: {
          ...res.body,
          action_history: extra.action_history,
          re_brief_status: extra.re_brief_status,
        },
      };
    }
    return res;
  }

  function actOnDecision(
    rawDecisionId: string,
    body: Record<string, unknown>,
    actorId = "operator",
  ): { status: number; body: Record<string, unknown> } {
    if (body.confirm !== true) {
      return {
        status: 400,
        body: { ok: false, error: "confirmation_required", message: "Explicit confirm: true is required." },
      };
    }
    const parsed = parseDecisionCompositeId(rawDecisionId);
    if (!parsed) {
      return { status: 400, body: { ok: false, error: "invalid_decision_id" } };
    }
    const action = typeof body.action === "string" ? body.action.trim().toLowerCase() : "";
    if (
      ![
        "answer",
        "cancel",
        "defer",
        "request_clarification",
        "re_brief",
        "resolve_case",
        "resolve_incident",
        "approve_task_review",
        "complete_task",
        "reopen_task",
        "return_to_in_progress",
      ].includes(action)
    ) {
      return { status: 400, body: { ok: false, error: "invalid_action" } };
    }
    const canonicalId = `${parsed.kind === "person_question" ? "question" : parsed.kind}:${parsed.sourceId}`;
    const rawIdem = typeof body.idempotency_key === "string" ? body.idempotency_key.trim() : "";
    if (body.idempotency_key !== undefined && body.idempotency_key !== null && (!rawIdem || rawIdem.length > 128)) {
      return { status: 400, body: { ok: false, error: "invalid_idempotency_key" } };
    }
    if (rawIdem) {
      const prev = safeQueryGet<{ outcome_json: string }>(
        "SELECT outcome_json FROM ceo_decision_actions WHERE hub_id = ? AND decision_id = ? AND idempotency_key = ?",
        [hubId, canonicalId, rawIdem],
      );
      if (prev) {
        try {
          return { status: 200, body: { ...JSON.parse(prev.outcome_json), duplicate: true } };
        } catch {
          return { status: 200, body: { ok: true, duplicate: true, id: canonicalId } };
        }
      }
    }

    const expectedState = typeof body.expected_state === "string" ? body.expected_state.trim() : "";
    const expectedRev = typeof body.expected_revision === "string" && body.expected_revision.trim()
      ? body.expected_revision.trim()
      : (typeof body.expected_revision_token === "string" ? body.expected_revision_token.trim() : "");
    const nowIso = now().toISOString();
    const nowMs = now().getTime();
    const cleanActor = String(actorId || "operator").trim().slice(0, 64) || "operator";

    const recordIdem = (resultBody: Record<string, unknown>) => {
      const key = rawIdem || `audit:${action}:${nowMs}:${Math.random().toString(36).slice(2, 8)}`;
      db.query(
        `INSERT OR IGNORE INTO ceo_decision_actions (hub_id, decision_id, idempotency_key, action, actor_id, outcome_json, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?)`,
      ).run(hubId, canonicalId, key, action, cleanActor, JSON.stringify(resultBody), nowIso);
    };

    if (action === "re_brief") {
      const detail = getDecisionDetail(rawDecisionId);
      if (detail.status !== 200) return detail;
      const existingRb = detail.body.re_brief_status as {
        status?: string;
        request_message_id?: number | null;
        room_id?: string | null;
        target_bot_id?: string | null;
        requested_at?: string;
      } | undefined;
      if (
        existingRb &&
        existingRb.status === "pending_reply" &&
        existingRb.requested_at &&
        nowMs - Date.parse(existingRb.requested_at) < 60_000
      ) {
        return {
          status: 200,
          body: {
            ok: true,
            duplicate: true,
            dedup_reason: "recent_rebrief_pending",
            id: canonicalId,
            action: "re_brief",
            status: "pending_reply",
            request_message_id: existingRb.request_message_id ?? null,
            room_id: existingRb.room_id ?? null,
            target_bot_id: existingRb.target_bot_id ?? null,
            requested_at: existingRb.requested_at,
          },
        };
      }
      const anchor = detail.body.source_anchor as DecisionSourceAnchor;
      const what = detail.body.what_and_why as Record<string, unknown>;
      const optRec = detail.body.options_and_recommendation as { options?: string[]; recommend?: string; reason?: string };
      const targetBotId = anchor.target_bot_id || deps.hubBotId;
      const targetRoom = anchor.room_id || (targetBotId === deps.hubBotId ? `direct:${deps.hubBotId}` : `direct:${targetBotId}`);
      const note = typeof body.note === "string" ? body.note.trim().slice(0, 400) : "";
      const optsText = (optRec.options && optRec.options.length > 0)
        ? optRec.options.map((o, i) => `${i + 1}) ${o}`).join(" / ")
        : "미정리(선택지 2~3개 제안 필요)";
      const externalApp = isExternalApplicationContext([
        String(what.title || ""),
        String(what.question || ""),
        String(what.situation || ""),
        String(what.raised || ""),
      ]);
      const prompt = [
        `[재브리핑 요청 · ${canonicalId}]`,
        `안건: ${String(what.title || canonicalId)}`,
        ...(what.created_at ? [`카드 기록 시각: ${String(what.created_at)}`] : []),
        ...(what.situation ? [`현재 카드 기록 배경: ${String(what.situation).slice(0, 300)}`] : []),
        `선택지: ${optsText}`,
        ...(optRec.recommend ? [`기존 추천: ${optRec.recommend}${optRec.reason ? ` (${optRec.reason})` : ""}`] : []),
        ...(what.due_at ? [`카드 기록 기한: ${String(what.due_at)}`] : []),
        ...(note ? [`대표님 메모: ${note}`] : []),
        externalApp
          ? "이 메시지에 바로 답장으로 (1) 최신 맥락 및 기존 카드 기록 대비 변경점(stale 항목) (2) 외부 공고 공식 마감과 내부 결정 기한 분리·자격 요건·현재 신청 상태 (3) 선택지·영향·추천과 근거를 재브리핑해 주세요. (재브리핑은 결정·종결이 아니며, 새 승인/질문 카드를 중복 생성하지 말고 동일 안건 ID로 이어가세요.)"
          : "이 메시지에 바로 답장으로 (1) 최신 맥락 및 기존 카드 기록 대비 변경점(stale 항목) (2) 확인된 핵심 사실·영향·제약(기한 포함) (3) 명확한 선택지·추천과 근거를 재브리핑해 주세요. (재브리핑은 결정·종결이 아니며, 새 승인/질문 카드를 중복 생성하지 말고 동일 안건 ID로 이어가세요.)",
      ].join("\n");
      const sent = deps.sendClarificationMessage({
        targetBotId,
        text: prompt,
        roomId: targetRoom,
      });
      if (!sent.ok) {
        return { status: 400, body: { ok: false, error: sent.error || "rebrief_send_failed" } };
      }
      const resBody = {
        ok: true,
        duplicate: false,
        id: canonicalId,
        action: "re_brief",
        status: "pending_reply",
        target_bot_id: targetBotId,
        request_message_id: sent.message_id ?? null,
        room_id: sent.room_id ?? targetRoom,
        requested_at: nowIso,
      };
      recordIdem(resBody);
      return { status: 200, body: resBody };
    }

    if (action === "request_clarification") {
      const detail = getDecisionDetail(rawDecisionId);
      if (detail.status !== 200) return detail;
      const anchor = detail.body.source_anchor as DecisionSourceAnchor;
      const what = detail.body.what_and_why as Record<string, unknown>;
      const optRec = detail.body.options_and_recommendation as { missing_fields?: string[] };
      const targetBotId = anchor.target_bot_id || deps.hubBotId;
      const note = typeof body.note === "string" ? body.note.trim().slice(0, 400) : "";
      const missingText = (optRec.missing_fields && optRec.missing_fields.length > 0)
        ? optRec.missing_fields.join(", ")
        : "핵심 근거·비용/조건·선택지";
      const prompt = [
        `[대표님 결정 보완 요청 · ${canonicalId}]`,
        `안건: ${String(what.title || canonicalId)}`,
        `보완 필요 항목: ${missingText}`,
        ...(note ? [`대표님 메모: ${note}`] : []),
        "대표님이 대화방을 뒤지지 않고 바로 결정하실 수 있도록 (1) 배경·사실 근거 (2) 비용/조건/영향 (3) 명확한 선택지 2~3개와 추천안 (4) 원본 출처 링크를 정리해 회신해 주세요.",
      ].join("\n");
      const sent = deps.sendClarificationMessage({
        targetBotId,
        text: prompt,
        roomId: anchor.room_id,
      });
      if (!sent.ok) {
        return { status: 400, body: { ok: false, error: sent.error || "clarification_send_failed" } };
      }
      const resBody = {
        ok: true,
        duplicate: false,
        id: canonicalId,
        action: "request_clarification",
        target_bot_id: targetBotId,
        message_id: sent.message_id ?? null,
        room_id: sent.room_id ?? null,
      };
      recordIdem(resBody);
      return { status: 200, body: resBody };
    }

    // Strict explicit-key authoritative linking ONLY: oc.key === 'incident:' + inc.target_key.
    // NEVER falls back to title matching across incidents.
    const resolveExplicitLinkedIncidentInTx = (ocKey: string, actor: string, tsIso: string): string[] => {
      if (!ocKey.startsWith("incident:")) return [];
      const targetKey = ocKey.slice("incident:".length);
      if (!targetKey) return [];
      const matched = safeQueryGet<{ target_key: string }>(
        "SELECT target_key FROM hub_open_incidents WHERE target_key = ? AND state = 'open'",
        [targetKey],
      );
      if (!matched) return [];
      db.query(
        "UPDATE hub_open_incidents SET state = 'resolved', resolved_at = ?, resolved_by = ?, updated_at = ? WHERE target_key = ? AND state = 'open'",
      ).run(tsIso, actor, tsIso, matched.target_key);
      return [`incident:${matched.target_key}`];
    };

    const settleLinkedQuestionsForOrgCaseInTx = (
      ocKey: string,
      outcomeText: string,
      tsIso: string,
    ): { closedIds: string[]; clearedKeys: string[] } => {
      const closedIds: string[] = [];
      const clearedKeys: string[] = [];
      const linkedPqs = safeQueryAll<{ id: number; key: string }>(
        `SELECT id, key
           FROM person_questions
          WHERE hub_id = ?
            AND key IN (?, ?)
            AND state IN ('new', 'open')`,
        [hubId, `queue:org-review:case:${ocKey}`, `queue:org-review:${ocKey}`],
      );
      for (const pq of linkedPqs) {
        db.query(
          `UPDATE person_questions
              SET state = 'settled', outcome = ?, closed_at = ?, told = 1
            WHERE hub_id = ? AND id = ? AND state IN ('new', 'open')`,
        ).run(outcomeText, tsIso, hubId, pq.id);
        closedIds.push(`question:${pq.id}`);
        clearedKeys.push(pq.key);
        const followers = safeQueryAll<{ id: number; key: string }>(
          "SELECT id, key FROM person_questions WHERE hub_id = ? AND follows = ? AND state IN ('new', 'open')",
          [hubId, pq.id],
        );
        for (const fl of followers) {
          db.query(
            `UPDATE person_questions
                SET state = 'settled', outcome = ?, closed_at = ?, told = 1
              WHERE hub_id = ? AND id = ? AND state IN ('new', 'open')`,
          ).run(outcomeText, tsIso, hubId, fl.id);
          closedIds.push(`question:${fl.id}`);
          clearedKeys.push(fl.key);
        }
      }
      return { closedIds, clearedKeys };
    };

    // Answering or cancelling a CEO question settles/cancels ONLY its explicitly keyed org_review_case
    // and NEVER marks any operational hub_open_incidents row as 'resolved'.
    const closeLinkedOrgCaseForQuestionInTx = (pqKey: string, targetState: "closed" | "cancelled"): string[] => {
      const ocKey = extractOrgCaseKeyFromPqKey(pqKey);
      if (!ocKey) return [];
      const oc = safeQueryGet<OrgCaseFullRow>(
        "SELECT * FROM org_review_cases WHERE key = ? AND state IN ('problem', 'person')",
        [ocKey],
      );
      if (!oc) return [];
      db.query(
        "UPDATE org_review_cases SET state = ?, fixed_at = '' WHERE key = ? AND state IN ('problem', 'person')",
      ).run(targetState, oc.key);
      return [`org_case:${oc.key}`];
    };

    if (parsed.kind === "person_question") {
      const qid = Number(parsed.sourceId);
      if (!Number.isInteger(qid) || qid <= 0) {
        return { status: 400, body: { ok: false, error: "invalid_question_id" } };
      }

      if (action === "answer") {
        const selected = typeof body.selected_option === "string" ? body.selected_option.trim().slice(0, 300) : "";
        const answerText = typeof body.answer_text === "string" ? body.answer_text.trim().slice(0, 1000) : "";
        const outcome = [selected, answerText].filter(Boolean).join(" — ");
        if (!outcome) {
          return { status: 400, body: { ok: false, error: "answer_required", message: "selected_option or answer_text is required." } };
        }

        const tx = db.transaction(() => {
          const row = safeQueryGet<PersonQuestionFullRow>(
            "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
            [hubId, qid],
          );
          if (!row) return { status: 404, body: { ok: false, error: "decision_not_found" } };
          const currentRev = revisionForQuestion(row);
          if (expectedState && row.state !== expectedState) {
            return {
              status: 409,
              body: { ok: false, error: "decision_state_conflict", state: row.state, outcome: row.outcome, revision_token: currentRev },
            };
          }
          if (expectedRev && currentRev !== expectedRev) {
            return {
              status: 409,
              body: { ok: false, error: "decision_state_conflict", state: row.state, outcome: row.outcome, revision_token: currentRev },
            };
          }
          if (row.state !== "new" && row.state !== "open") {
            return {
              status: 409,
              body: { ok: false, error: "decision_already_closed", state: row.state, outcome: row.outcome, closed_at: row.closed_at, revision_token: currentRev },
            };
          }
          const dueMs = parseDueMs(row.due_at);
          if (dueMs !== null && dueMs < nowMs) {
            return {
              status: 409,
              body: { ok: false, error: "decision_expired", state: row.state, due_at: row.due_at, revision_token: currentRev },
            };
          }

          db.query(
            `UPDATE person_questions
                SET state = 'answered', outcome = ?, closed_at = ?, told = 1
              WHERE hub_id = ? AND id = ? AND state IN ('new', 'open')`,
          ).run(outcome, nowIso, hubId, row.id);

          // Close any follower questions tied to this primary question.
          db.query(
            `UPDATE person_questions
                SET state = 'answered', outcome = ?, closed_at = ?, told = 1
              WHERE hub_id = ? AND follows = ? AND state IN ('new', 'open')`,
          ).run(outcome, nowIso, hubId, row.id);

          // Atomic closure: settle ONLY explicitly keyed org_review_case (NEVER resolves hub_open_incidents).
          const closedLinkedIds = closeLinkedOrgCaseForQuestionInTx(row.key, "closed");

          const updated = safeQueryGet<PersonQuestionFullRow>(
            "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
            [hubId, row.id],
          )!;
          const resBody = {
            ok: true,
            duplicate: false,
            id: canonicalId,
            action: "answer",
            state: updated.state,
            outcome: updated.outcome,
            closed_at: updated.closed_at,
            closed_linked_ids: closedLinkedIds,
            revision_token: revisionForQuestion(updated),
          };
          recordIdem(resBody);
          return { status: 200, body: resBody, notifyRow: row };
        }).immediate();

        if (tx.status === 200 && tx.notifyRow) {
          const row = tx.notifyRow;
          deps.clearBriefingByKey?.(row.key);
          if (row.bot_id && deps.isValidBot(row.bot_id)) {
            deps.notifyBotDecision(
              row.bot_id,
              `[대표님 결정 완료 · 질문 #${row.id}] "${row.title}"\n결정: ${outcome}\n이 결정에 따라 후속 조치를 진행해 주세요.`,
            );
          }
          deps.onStateChanged?.();
        }
        return { status: tx.status, body: tx.body };
      }

      if (action === "cancel") {
        const rawReason = typeof body.reason === "string" ? body.reason.trim().slice(0, 400) : "";
        const outcome = rawReason ? `취소(불필요·철회): ${rawReason}` : "취소(불필요·철회)";
        const tx = db.transaction(() => {
          const row = safeQueryGet<PersonQuestionFullRow>(
            "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
            [hubId, qid],
          );
          if (!row) return { status: 404, body: { ok: false, error: "decision_not_found" } };
          const currentRev = revisionForQuestion(row);
          if ((expectedState && row.state !== expectedState) || (expectedRev && currentRev !== expectedRev)) {
            return {
              status: 409,
              body: { ok: false, error: "decision_state_conflict", state: row.state, outcome: row.outcome, revision_token: currentRev },
            };
          }
          if (row.state !== "new" && row.state !== "open") {
            return {
              status: 409,
              body: { ok: false, error: "decision_already_closed", state: row.state, outcome: row.outcome, closed_at: row.closed_at, revision_token: currentRev },
            };
          }
          db.query(
            `UPDATE person_questions
                SET state = 'settled', outcome = ?, closed_at = ?, told = 1
              WHERE hub_id = ? AND id = ? AND state IN ('new', 'open')`,
          ).run(outcome, nowIso, hubId, row.id);
          db.query(
            `UPDATE person_questions
                SET state = 'settled', outcome = ?, closed_at = ?, told = 1
              WHERE hub_id = ? AND follows = ? AND state IN ('new', 'open')`,
          ).run(outcome, nowIso, hubId, row.id);

          // Atomic closure: cancel ONLY explicitly keyed org_review_case (NEVER resolves hub_open_incidents).
          const closedLinkedIds = closeLinkedOrgCaseForQuestionInTx(row.key, "cancelled");

          const updated = safeQueryGet<PersonQuestionFullRow>(
            "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
            [hubId, row.id],
          )!;
          const resBody = {
            ok: true,
            duplicate: false,
            id: canonicalId,
            action: "cancel",
            actor_id: cleanActor,
            state: updated.state,
            outcome: updated.outcome,
            closed_at: updated.closed_at,
            closed_linked_ids: closedLinkedIds,
            revision_token: revisionForQuestion(updated),
          };
          recordIdem(resBody);
          return { status: 200, body: resBody, notifyRow: row };
        }).immediate();

        if (tx.status === 200 && tx.notifyRow) {
          const row = tx.notifyRow;
          if (row.own_card === 1 && row.approval_id) {
            deps.cancelCard?.(row.approval_id, outcome);
          }
          deps.clearBriefingByKey?.(row.key);
          if (row.bot_id && deps.isValidBot(row.bot_id)) {
            deps.notifyBotDecision(
              row.bot_id,
              `[대표님 취소 · 질문 #${row.id}] "${row.title}"\n결과: ${outcome}\n승인이 아니므로 이 안건은 진행하지 말고 종료해 주세요.`,
            );
          }
          deps.onStateChanged?.();
        }
        return { status: tx.status, body: tx.body };
      }

      if (action === "defer") {
        const rawHours = Number(body.defer_hours ?? 24);
        const deferHours = Number.isFinite(rawHours) ? Math.min(168, Math.max(1, Math.round(rawHours))) : 24;
        const nextAt = new Date(nowMs + deferHours * 3600_000).toISOString();

        const tx = db.transaction(() => {
          const row = safeQueryGet<PersonQuestionFullRow>(
            "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
            [hubId, qid],
          );
          if (!row) return { status: 404, body: { ok: false, error: "decision_not_found" } };
          const currentRev = revisionForQuestion(row);
          if ((expectedState && row.state !== expectedState) || (expectedRev && currentRev !== expectedRev)) {
            return {
              status: 409,
              body: { ok: false, error: "decision_state_conflict", state: row.state, revision_token: currentRev },
            };
          }
          if (row.state !== "new" && row.state !== "open") {
            return {
              status: 409,
              body: { ok: false, error: "decision_already_closed", state: row.state, revision_token: currentRev },
            };
          }
          db.query(
            "UPDATE person_questions SET next_at = ? WHERE hub_id = ? AND id = ?",
          ).run(nextAt, hubId, row.id);
          const updated = safeQueryGet<PersonQuestionFullRow>(
            "SELECT * FROM person_questions WHERE hub_id = ? AND id = ?",
            [hubId, row.id],
          )!;
          const resBody = {
            ok: true,
            duplicate: false,
            id: canonicalId,
            action: "defer",
            state: updated.state,
            next_at: updated.next_at,
            revision_token: revisionForQuestion(updated),
          };
          recordIdem(resBody);
          return { status: 200, body: resBody };
        }).immediate();
        if (tx.status === 200) deps.onStateChanged?.();
        return tx;
      }
    }

    if (parsed.kind === "org_case" && (action === "resolve_case" || action === "cancel")) {
      const rawReason = typeof body.reason === "string" ? body.reason.trim().slice(0, 400) : "";
      const outcomeLabel = action === "cancel"
        ? (rawReason ? `취소(불필요): ${rawReason}` : "취소(불필요)")
        : (rawReason ? `정리 완료: ${rawReason}` : "정리 완료");
      const tx = db.transaction(() => {
        const oc = safeQueryGet<OrgCaseFullRow>("SELECT * FROM org_review_cases WHERE key = ?", [parsed.sourceId]);
        if (!oc) return { status: 404, body: { ok: false, error: "decision_not_found" } };
        const currentRev = revisionForOrgCase(oc);
        if ((expectedState && oc.state !== expectedState) || (expectedRev && currentRev !== expectedRev)) {
          return { status: 409, body: { ok: false, error: "decision_state_conflict", state: oc.state, revision_token: currentRev } };
        }
        if (oc.state !== "problem" && oc.state !== "person") {
          return { status: 409, body: { ok: false, error: "decision_already_closed", state: oc.state, revision_token: currentRev } };
        }
        if (action === "resolve_case") {
          db.query("UPDATE org_review_cases SET state = 'resolved', fixed_at = ? WHERE key = ?").run(nowIso, oc.key);
        } else {
          db.query("UPDATE org_review_cases SET state = 'cancelled', fixed_at = '' WHERE key = ?").run(oc.key);
        }

        // Atomic bidirectional closure (strict explicit-key ONLY):
        // - settle explicitly keyed person_questions
        // - ONLY resolve_case (NEVER cancel!) resolves an explicitly keyed `incident:<target_key>` row.
        const settledPqs = settleLinkedQuestionsForOrgCaseInTx(oc.key, outcomeLabel, nowIso);
        const resolvedIncs = action === "resolve_case"
          ? resolveExplicitLinkedIncidentInTx(oc.key, cleanActor, nowIso)
          : [];
        const closedLinkedIds = [...settledPqs.closedIds, ...resolvedIncs];

        const updated = safeQueryGet<OrgCaseFullRow>("SELECT * FROM org_review_cases WHERE key = ?", [oc.key])!;
        const resBody = {
          ok: true,
          duplicate: false,
          id: canonicalId,
          action,
          actor_id: cleanActor,
          state: updated.state,
          outcome: outcomeLabel,
          fixed_at: updated.fixed_at,
          closed_linked_ids: closedLinkedIds,
          revision_token: revisionForOrgCase(updated),
        };
        recordIdem(resBody);
        return { status: 200, body: resBody, clearedKeys: settledPqs.clearedKeys };
      }).immediate();
      if (tx.status === 200) {
        for (const k of tx.clearedKeys ?? []) deps.clearBriefingByKey?.(k);
        deps.onStateChanged?.();
      }
      return { status: tx.status, body: tx.body };
    }

    if (parsed.kind === "incident" && (action === "resolve_incident" || action === "cancel")) {
      const rawReason = typeof body.reason === "string" ? body.reason.trim().slice(0, 400) : "";
      const outcomeLabel = action === "cancel"
        ? (rawReason ? `취소(불필요): ${rawReason}` : "취소(불필요)")
        : (rawReason ? `해소 확인: ${rawReason}` : "해소 확인");
      const tx = db.transaction(() => {
        const inc = safeQueryGet<IncidentFullRow>(
          "SELECT target_key, title, state, opened_at, opened_by, resolved_at FROM hub_open_incidents WHERE target_key = ?",
          [parsed.sourceId],
        );
        if (!inc) return { status: 404, body: { ok: false, error: "decision_not_found" } };
        const currentRev = revisionForIncident(inc);
        if ((expectedState && inc.state !== expectedState) || (expectedRev && currentRev !== expectedRev)) {
          return { status: 409, body: { ok: false, error: "decision_state_conflict", state: inc.state, revision_token: currentRev } };
        }
        if (inc.state !== "open") {
          return { status: 409, body: { ok: false, error: "decision_already_closed", state: inc.state, revision_token: currentRev } };
        }
        if (action === "resolve_incident") {
          db.query(
            "UPDATE hub_open_incidents SET state = 'resolved', resolved_at = ?, resolved_by = ?, updated_at = ? WHERE target_key = ?",
          ).run(nowIso, cleanActor, nowIso, inc.target_key);
        } else {
          // `cancel` records an explicit non-resolved dismissal state — NEVER falsely marks fault as 'resolved'!
          db.query(
            "UPDATE hub_open_incidents SET state = 'dismissed', resolved_at = NULL, resolved_by = ?, updated_at = ? WHERE target_key = ?",
          ).run(`dismissed:${cleanActor}`, nowIso, inc.target_key);
        }

        // Atomic bidirectional closure (strict explicit-key ONLY: key === 'incident:' + inc.target_key; ZERO title matching!).
        const linkedOc = safeQueryGet<OrgCaseFullRow>(
          "SELECT * FROM org_review_cases WHERE state IN ('problem', 'person') AND key = ?",
          [`incident:${inc.target_key}`],
        );
        const closedLinkedIds: string[] = [];
        const clearedKeys: string[] = [];
        if (linkedOc) {
          if (action === "resolve_incident") {
            db.query(
              "UPDATE org_review_cases SET state = 'resolved', fixed_at = ? WHERE key = ? AND state IN ('problem', 'person')",
            ).run(nowIso, linkedOc.key);
          } else {
            db.query(
              "UPDATE org_review_cases SET state = 'cancelled', fixed_at = '' WHERE key = ? AND state IN ('problem', 'person')",
            ).run(linkedOc.key);
          }
          closedLinkedIds.push(`org_case:${linkedOc.key}`);
          const settled = settleLinkedQuestionsForOrgCaseInTx(linkedOc.key, outcomeLabel, nowIso);
          closedLinkedIds.push(...settled.closedIds);
          clearedKeys.push(...settled.clearedKeys);
        }

        const updated = safeQueryGet<IncidentFullRow>(
          "SELECT target_key, title, state, opened_at, opened_by, resolved_at FROM hub_open_incidents WHERE target_key = ?",
          [inc.target_key],
        )!;
        const resBody = {
          ok: true,
          duplicate: false,
          id: canonicalId,
          action,
          actor_id: cleanActor,
          state: updated.state,
          outcome: outcomeLabel,
          resolved_at: updated.resolved_at,
          closed_linked_ids: closedLinkedIds,
          revision_token: revisionForIncident(updated),
        };
        recordIdem(resBody);
        return { status: 200, body: resBody, clearedKeys };
      }).immediate();
      if (tx.status === 200) {
        for (const k of tx.clearedKeys ?? []) deps.clearBriefingByKey?.(k);
        deps.onStateChanged?.();
      }
      return { status: tx.status, body: tx.body };
    }

    if (
      parsed.kind === "task_review" &&
      (action === "approve_task_review" ||
        action === "complete_task" ||
        action === "reopen_task" ||
        action === "return_to_in_progress")
    ) {
      const tid = parsePositiveIntId(parsed.sourceId);
      if (!tid) {
        return { status: 400, body: { ok: false, error: "invalid_task_id" } };
      }
      const isApprove = action === "approve_task_review" || action === "complete_task";
      const normalizedAction = isApprove ? "approve_task_review" : "reopen_task";
      const rawNote = typeof body.note === "string" && body.note.trim()
        ? body.note.trim().slice(0, 400)
        : (typeof body.reason === "string" ? body.reason.trim().slice(0, 400) : "");
      const updateText = isApprove
        ? (rawNote ? `대표님 완료 승인: ${rawNote}` : "대표님 완료 승인")
        : (rawNote ? `대표님 반려(진행 중으로 되돌림): ${rawNote}` : "대표님 반려(진행 중으로 되돌림)");

      const taskCols = new Set(
        safeQueryAll<{ name: string }>("PRAGMA table_info(tasks)").map((c) => c.name),
      );
      const chatRoomCols = new Set(
        safeQueryAll<{ name: string }>("PRAGMA table_info(chat_rooms)").map((c) => c.name),
      );
      const hasBotSchedules = Boolean(
        safeQueryGet<{ name: string }>("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'bot_schedules'"),
      );
      const hasScheduleSeries = Boolean(
        safeQueryGet<{ name: string }>("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'bot_schedule_series'"),
      );

      const tx = db.transaction(() => {
        const tk = safeQueryGet<TaskFullRow>("SELECT * FROM tasks WHERE id = ?", [tid]);
        if (!tk) return { status: 404, body: { ok: false, error: "decision_not_found" } };
        const currentRev = revisionForTaskReview(tk);
        if ((expectedState && tk.status !== expectedState) || (expectedRev && currentRev !== expectedRev)) {
          return {
            status: 409,
            body: {
              ok: false,
              error: "decision_state_conflict",
              state: tk.status,
              completed_at: tk.completed_at || null,
              revision_token: currentRev,
            },
          };
        }
        if (tk.status !== "review") {
          return {
            status: 409,
            body: {
              ok: false,
              error: "decision_already_closed",
              state: tk.status,
              completed_at: tk.completed_at || null,
              revision_token: currentRev,
            },
          };
        }

        const targetStatus = isApprove ? "done" : "in_progress";
        const nextCompletedAt = isApprove ? (tk.completed_at || nowIso) : null;
        const nextUpdatesJson = appendTaskUpdateJson(tk.updates_json, {
          at: nowIso,
          by: cleanActor,
          kind: isApprove ? "status" : "followup",
          text: updateText,
        });
        const nextRevision = (Number.isInteger(Number(tk.revision)) && Number(tk.revision) >= 1 ? Number(tk.revision) : 1) + 1;

        const setClauses: string[] = ["status = ?", "updated_at = ?"];
        const params: unknown[] = [targetStatus, nowIso];
        if (taskCols.has("completed_at")) {
          setClauses.push("completed_at = ?");
          params.push(nextCompletedAt);
        }
        if (taskCols.has("updates_json")) {
          setClauses.push("updates_json = ?");
          params.push(nextUpdatesJson);
        }
        if (taskCols.has("latest_update")) {
          setClauses.push("latest_update = ?");
          params.push(updateText);
        }
        if (!isApprove && taskCols.has("responded_json")) {
          setClauses.push("responded_json = '[]'");
        }
        if (taskCols.has("revision")) {
          setClauses.push("revision = ?");
          params.push(nextRevision);
        }
        if (taskCols.has("version")) {
          setClauses.push("version = version + 1");
        }
        params.push(tk.id);
        db.query(`UPDATE tasks SET ${setClauses.join(", ")} WHERE id = ? AND status = 'review'`).run(...params);

        // Set status_changed_at / status_changed_by AFTER the status UPDATE so we override
        // any `tasks_status_changed` AFTER UPDATE trigger with the exact timestamp & actor.
        const statusActor = deps.isValidBot(cleanActor) ? cleanActor : "human";
        if (taskCols.has("status_changed_at") && taskCols.has("status_changed_by")) {
          db.query("UPDATE tasks SET status_changed_at = ?, status_changed_by = ? WHERE id = ?")
            .run(nowIso, statusActor, tk.id);
        } else if (taskCols.has("status_changed_by")) {
          db.query("UPDATE tasks SET status_changed_by = ? WHERE id = ?").run(statusActor, tk.id);
        }

        const closedLinkedIds: string[] = [];
        const clearedKeys: string[] = [];

        if (isApprove) {
          if (chatRoomCols.has("status") && chatRoomCols.has("completed_at")) {
            db.query(
              "UPDATE chat_rooms SET status = 'completed', completed_at = ?, updated_at = ? WHERE id = ? AND deleted = 0",
            ).run(nextCompletedAt, nowIso, `task:${tk.id}`);
          }
          if (hasBotSchedules) {
            db.query(
              "UPDATE bot_schedules SET status = 'done', updated_at = ? WHERE task_id = ? AND status IN ('pending', 'hold', 'deferred') AND datetime(scheduled_at) <= datetime(?)",
            ).run(nowIso, tk.id, nowIso);
          }
          if (hasScheduleSeries && hasBotSchedules) {
            db.query(
              `UPDATE bot_schedule_series SET active = 0, updated_at = ?
                WHERE task_id = ? AND active = 1 AND NOT EXISTS (
                  SELECT 1 FROM bot_schedules
                   WHERE task_id = ? AND status != 'done' AND datetime(scheduled_at) > datetime(?)
                )`,
            ).run(nowIso, tk.id, tk.id, nowIso);
          }
          const linkedPqs = safeQueryAll<{ id: number; key: string }>(
            "SELECT id, key FROM person_questions WHERE hub_id = ? AND task_id = ? AND state IN ('new', 'open')",
            [hubId, tk.id],
          );
          for (const pq of linkedPqs) {
            db.query(
              `UPDATE person_questions
                  SET state = 'settled', outcome = ?, closed_at = ?, told = 1
                WHERE hub_id = ? AND id = ? AND state IN ('new', 'open')`,
            ).run(updateText, nowIso, hubId, pq.id);
            closedLinkedIds.push(`question:${pq.id}`);
            clearedKeys.push(pq.key);
          }
        }

        const updated = safeQueryGet<TaskFullRow>("SELECT * FROM tasks WHERE id = ?", [tk.id])!;
        const resBody = {
          ok: true,
          duplicate: false,
          id: canonicalId,
          action: normalizedAction,
          actor_id: cleanActor,
          state: updated.status,
          status: updated.status,
          outcome: updateText,
          completed_at: updated.completed_at || null,
          task_id: updated.id,
          closed_linked_ids: closedLinkedIds,
          revision_token: revisionForTaskReview(updated),
        };
        recordIdem(resBody);
        return {
          status: 200,
          body: resBody,
          clearedKeys,
          taskRow: updated,
        };
      }).immediate();

      if (tx.status === 200 && tx.taskRow) {
        for (const k of tx.clearedKeys ?? []) deps.clearBriefingByKey?.(k);
        const assignees = parseAssigneesJson(tx.taskRow.assignees_json);
        const targetBot = assignees.find((id) => id !== deps.hubBotId && deps.isValidBot(id))
          ?? assignees.find((id) => deps.isValidBot(id))
          ?? null;
        if (isApprove) {
          if (targetBot && targetBot !== deps.hubBotId) {
            deps.notifyBotDecision(
              targetBot,
              `[대표님 완료 승인 · 업무 #${tx.taskRow.id}] "${tx.taskRow.title}"\n${updateText}`,
            );
          }
        } else if (targetBot) {
          const reworkMsg = `[대표님 완료 검토 반려 · 업무 #${tx.taskRow.id}] "${tx.taskRow.title}"\n${updateText}\n상태가 진행 중(in_progress)으로 되돌아갔습니다. 보완 후 다시 보고해 주세요.`;
          const taskRoom = String(tx.taskRow.room_id || "").trim();
          if (taskRoom) {
            deps.sendClarificationMessage({
              targetBotId: targetBot,
              text: reworkMsg,
              roomId: taskRoom,
            });
          } else if (targetBot !== deps.hubBotId) {
            deps.notifyBotDecision(targetBot, reworkMsg);
          }
        }
        deps.onStateChanged?.();
      }
      return { status: tx.status, body: tx.body };
    }

    return {
      status: 400,
      body: {
        ok: false,
        error: "unsupported_action_for_kind",
        message: "Use official /api/approvals/:id/decide for approval cards.",
      },
    };
  }

  return {
    listDecisions,
    getDecisionDetail,
    actOnDecision,
    getCanonicalSummary,
  };
}
