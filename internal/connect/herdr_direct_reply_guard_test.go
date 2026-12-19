package connect

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

// directReplyHub is a fake broker that records /send-message traffic and serves
// GET /api/rooms/{room}/messages from an in-memory page so the direct-reply
// fallback guard can be exercised end to end.
type directReplyHub struct {
	client    *hub.Client
	mu        sync.Mutex
	sent      []hub.SendMessageRequest
	roomMsgs  map[string][]hub.Message
	roomErr   bool
	roomDelay time.Duration
	roomCalls []string
}

func newDirectReplyHub(t *testing.T) *directReplyHub {
	t.Helper()
	rec := &directReplyHub{roomMsgs: map[string][]hub.Message{}}
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path == "/list-room-messages" || (strings.HasPrefix(r.URL.Path, "/api/rooms/") && strings.HasSuffix(r.URL.Path, "/messages")) {
			room := ""
			callURI := r.URL.RequestURI()
			if r.URL.Path == "/list-room-messages" {
				var body struct {
					RoomID string `json:"room_id"`
					Limit  int    `json:"limit"`
				}
				_ = json.NewDecoder(r.Body).Decode(&body)
				room = body.RoomID
				callURI = fmt.Sprintf("/list-room-messages?room_id=%s&limit=%d", room, body.Limit)
			} else {
				room = strings.TrimSuffix(strings.TrimPrefix(r.URL.Path, "/api/rooms/"), "/messages")
			}
			rec.mu.Lock()
			rec.roomCalls = append(rec.roomCalls, callURI)
			msgs := rec.roomMsgs[room]
			fail := rec.roomErr
			delay := rec.roomDelay
			rec.mu.Unlock()
			if delay > 0 {
				time.Sleep(delay)
			}
			if fail {
				w.WriteHeader(http.StatusInternalServerError)
				fmt.Fprint(w, `{"error":"simulated room api outage"}`)
				return
			}
			page := struct {
				Messages     []hub.Message `json:"messages"`
				HasMore      bool          `json:"has_more"`
				NextBeforeID int64         `json:"next_before_id"`
			}{Messages: msgs}
			_ = json.NewEncoder(w).Encode(page)
			return
		}
		switch r.URL.Path {
		case "/register":
			fmt.Fprint(w, `{"id":"herdr-direct-peer"}`)
		case "/send-message":
			var req hub.SendMessageRequest
			if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
				w.WriteHeader(http.StatusBadRequest)
				fmt.Fprint(w, `{"error":"bad json"}`)
				return
			}
			rec.mu.Lock()
			rec.sent = append(rec.sent, req)
			rec.mu.Unlock()
			fmt.Fprint(w, `{"ok":true}`)
		default:
			fmt.Fprint(w, `{"ok":true}`)
		}
	}))
	t.Cleanup(ts.Close)
	hc := hub.New(config.Config{BrokerURL: ts.URL, Name: "herdr-direct-test", StateDir: t.TempDir()})
	if err := hc.SavePeerID("herdr-direct-peer"); err != nil {
		t.Fatal(err)
	}
	rec.client = hc
	return rec
}

func (r *directReplyHub) messages() []hub.SendMessageRequest {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]hub.SendMessageRequest, len(r.sent))
	copy(out, r.sent)
	return out
}

func (r *directReplyHub) roomRequestURIs() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]string, len(r.roomCalls))
	copy(out, r.roomCalls)
	return out
}

func (r *directReplyHub) setRoomMessages(room string, msgs []hub.Message) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.roomMsgs[room] = msgs
}

type directReplyFixture struct {
	hub    *directReplyHub
	runner *loopGuardRunner
	agent  *HerdrAgent
	logMu  sync.Mutex
	logs   []string
}

func newDirectReplyFixture(t *testing.T) *directReplyFixture {
	t.Helper()
	h := newDirectReplyHub(t)
	r := newLoopGuardRunner()
	fx := &directReplyFixture{hub: h, runner: r}
	fx.agent = &HerdrAgent{
		Hub:                 h.client,
		Runner:              r,
		Terminal:            "t-direct",
		Alias:               "DirectBot",
		CLI:                 "agy",
		BusyPolicy:          "queue",
		ReplyWait:           250 * time.Millisecond,
		ReplyPollInterval:   time.Millisecond,
		PostWaitSettleGrace: 2 * time.Millisecond,
		ScreenActivityFn:    func(string) bool { return false },
		LiveStatusFn:        func(string) string { return "" },
		Logger: func(line string) {
			fx.logMu.Lock()
			fx.logs = append(fx.logs, line)
			fx.logMu.Unlock()
		},
	}
	return fx
}

func (f *directReplyFixture) logLines() []string {
	f.logMu.Lock()
	defer f.logMu.Unlock()
	out := make([]string, len(f.logs))
	copy(out, f.logs)
	return out
}

func directReplyIncomingMsg(id int64, roomID, text string) hub.Message {
	return hub.Message{ID: id, FromID: "ceo", FromAlias: "CEO", FromRole: "human", FromKind: "peer", RoomID: roomID, Text: text, SentAt: "2026-12-19T07:00:00.000Z"}
}

func directReplyRoomMessage(id int64, fromID, fromAlias, fromKind, roomID, text string) hub.Message {
	return hub.Message{ID: id, FromID: fromID, FromAlias: fromAlias, FromKind: fromKind, RoomID: roomID, Text: text, SentAt: "2026-12-19T07:00:01.000Z"}
}

// TestHerdrDirectReplyGuardSuppressesFalseNoResponseWarning covers the CEO bug:
// the agent inside the terminal already answered via `peers send` /
// POST /api/messages, so the terminal-only watcher must NOT post the
// "새 응답을 감지하지 못했습니다" warning afterwards.
func TestHerdrDirectReplyGuardSuppressesFalseNoResponseWarning(t *testing.T) {
	fx := newDirectReplyFixture(t)
	fx.hub.setRoomMessages("room-main", []hub.Message{
		directReplyRoomMessage(1002, "herdr-direct-peer", "DirectBot", "peer", "room-main", "보고서 정리 완료했습니다. 결과 파일 링크까지 만들어뒀어요."),
		directReplyRoomMessage(1001, "ceo", "CEO", "peer", "room-main", "보고서 정리해줘"),
	})
	msg := directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if got := fx.hub.messages(); len(got) != 0 {
		t.Fatalf("expected zero fallback sends when the peer already replied directly, got %+v", got)
	}
	joined := strings.Join(fx.logLines(), "\n")
	if !strings.Contains(joined, "suppressed no-response warning: direct reply already sent") {
		t.Fatalf("expected suppression log line, got %q", joined)
	}
	uris := fx.hub.roomRequestURIs()
	if len(uris) == 0 {
		t.Fatal("expected the guard to query the broker room messages API")
	}
	for _, uri := range uris {
		if !strings.Contains(uri, "limit=") {
			t.Fatalf("expected a bounded limit query on %q", uri)
		}
	}
}

// TestHerdrDirectReplyGuardKeepsWarningWithoutDirectReply: with no peer reply
// after the incoming message, the legacy warning is still posted verbatim.
func TestHerdrDirectReplyGuardKeepsWarningWithoutDirectReply(t *testing.T) {
	fx := newDirectReplyFixture(t)
	fx.hub.setRoomMessages("room-main", []hub.Message{
		directReplyRoomMessage(1001, "ceo", "CEO", "peer", "room-main", "보고서 정리해줘"),
	})
	msg := directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	sent := fx.hub.messages()
	if len(sent) != 1 || !strings.Contains(sent[0].Text, "새 응답을 감지하지 못했습니다") {
		t.Fatalf("expected the legacy no-response warning, got %+v", sent)
	}
	if strings.Contains(strings.Join(fx.logLines(), "\n"), "suppressed no-response warning") {
		t.Fatal("must not log a suppression when no direct reply exists")
	}
}

// TestHerdrDirectReplyGuardIgnoresOtherPeersAndEarlierMessages: replies from
// OTHER peers after the incoming message, or own messages BEFORE it, never
// suppress the warning.
func TestHerdrDirectReplyGuardIgnoresOtherPeersAndEarlierMessages(t *testing.T) {
	tests := []struct {
		name string
		room []hub.Message
	}{
		{
			name: "other peer replied after incoming",
			room: []hub.Message{
				directReplyRoomMessage(1003, "other-bot", "OtherBot", "openbot", "room-main", "다른 봇이 단 답변입니다"),
				directReplyRoomMessage(1001, "ceo", "CEO", "peer", "room-main", "보고서 정리해줘"),
			},
		},
		{
			name: "own message before incoming id",
			room: []hub.Message{
				directReplyRoomMessage(999, "herdr-direct-peer", "DirectBot", "peer", "room-main", "이전 턴에 보낸 답변입니다"),
				directReplyRoomMessage(1001, "ceo", "CEO", "peer", "room-main", "보고서 정리해줘"),
			},
		},
		{
			name: "own message before incoming sent_at",
			room: []hub.Message{
				{ID: 0, FromID: "herdr-direct-peer", FromAlias: "DirectBot", FromKind: "peer", RoomID: "room-main", Text: "이전 턴에 보낸 답변입니다", SentAt: "2026-12-19T06:59:59.000Z"},
				directReplyRoomMessage(1001, "ceo", "CEO", "peer", "room-main", "보고서 정리해줘"),
			},
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newDirectReplyFixture(t)
			fx.hub.setRoomMessages("room-main", tc.room)
			msg := directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
				t.Fatalf("HandleMessages: %v", err)
			}
			sent := fx.hub.messages()
			if len(sent) != 1 || !strings.Contains(sent[0].Text, "새 응답을 감지하지 못했습니다") {
				t.Fatalf("expected the legacy no-response warning, got %+v", sent)
			}
		})
	}
}

// TestHerdrDirectReplyGuardIgnoresOwnStatusLines: the bridge's own operational
// status lines (dispatcher acks, fallback warnings, progress ticks — including
// coalesced combinations) posted after the incoming message are bookkeeping,
// not direct replies, so the warning stays visible.
func TestHerdrDirectReplyGuardIgnoresOwnStatusLines(t *testing.T) {
	tests := []struct {
		name string
		text string
	}{
		{name: "dispatcher ack", text: "⏳ 접수했습니다 — 백그라운드에서 진행 중입니다. 완료되는 대로 바로 보고드리겠습니다."},
		{name: "task split ack", text: "⏳ 접수했습니다 — 업무 #12(업무방) 전용 업무방으로 분리해 진행 중입니다."},
		{name: "progress tick", text: "⏳ [DirectBot] 아직 작업 진행 중입니다 (run_command). 완료되면 바로 답변 보낼게요."},
		{name: "delayed tick", text: "⏳ [DirectBot] 터미널(t-direct) 응답이 지연되고 있습니다 (시간 초과)."},
		{name: "prior warning", text: "⚠️ [DirectBot] 터미널(t-direct)에서 새 응답을 감지하지 못했습니다."},
		{name: "queued notice", text: "📨 [DirectBot] 메인 세션 작업 중이라 터미널(t-direct) 입력 대기열에 전달했습니다. 현재 턴이 끝나면 이어서 답변할게요."},
		{name: "coalesced statuses", text: "⏳ 접수했습니다 — 백그라운드에서 진행 중입니다.\n\n⏳ [DirectBot] 아직 작업 진행 중입니다."},
		{name: "empty text", text: "   "},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newDirectReplyFixture(t)
			fx.hub.setRoomMessages("room-main", []hub.Message{
				directReplyRoomMessage(1002, "herdr-direct-peer", "DirectBot", "peer", "room-main", tc.text),
				directReplyRoomMessage(1001, "ceo", "CEO", "peer", "room-main", "보고서 정리해줘"),
			})
			msg := directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
				t.Fatalf("HandleMessages: %v", err)
			}
			sent := fx.hub.messages()
			if len(sent) != 1 || !strings.Contains(sent[0].Text, "새 응답을 감지하지 못했습니다") {
				t.Fatalf("expected the legacy no-response warning, got %+v", sent)
			}
		})
	}
}

// TestHerdrDirectReplyGuardFailsSafeOnRoomAPIErrors: transport errors and
// timeouts inside the guard keep the legacy warning behavior (never crash,
// never silently swallow the fallback).
func TestHerdrDirectReplyGuardFailsSafeOnRoomAPIErrors(t *testing.T) {
	t.Run("http error", func(t *testing.T) {
		fx := newDirectReplyFixture(t)
		fx.hub.mu.Lock()
		fx.hub.roomErr = true
		fx.hub.mu.Unlock()
		msg := directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")
		if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}
		sent := fx.hub.messages()
		if len(sent) != 1 || !strings.Contains(sent[0].Text, "새 응답을 감지하지 못했습니다") {
			t.Fatalf("expected fail-safe warning, got %+v", sent)
		}
		if !strings.Contains(strings.Join(fx.logLines(), "\n"), "direct-reply check failed; keeping no-response warning") {
			t.Fatal("expected a fail-safe log line")
		}
	})
	t.Run("latency budget timeout", func(t *testing.T) {
		fx := newDirectReplyFixture(t)
		fx.hub.mu.Lock()
		fx.hub.roomDelay = 500 * time.Millisecond
		fx.hub.mu.Unlock()
		msg := directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")
		start := time.Now()
		if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}
		if elapsed := time.Since(start); elapsed > time.Second {
			t.Fatalf("guard exceeded its latency budget: %v", elapsed)
		}
		sent := fx.hub.messages()
		if len(sent) != 1 || !strings.Contains(sent[0].Text, "새 응답을 감지하지 못했습니다") {
			t.Fatalf("expected fail-safe warning, got %+v", sent)
		}
	})
}

// TestHerdrDirectReplyGuardCoversDMRoomThreads: the guard queries the exact
// reply room (`direct:`/`peer:` threads included) the fallback would post to.
func TestHerdrDirectReplyGuardCoversDMRoomThreads(t *testing.T) {
	for _, roomID := range []string{"direct:ceo", "peer:ceo:herdr-direct-peer"} {
		t.Run(roomID, func(t *testing.T) {
			fx := newDirectReplyFixture(t)
			fx.hub.setRoomMessages(roomID, []hub.Message{
				directReplyRoomMessage(2002, "herdr-direct-peer", "DirectBot", "peer", roomID, "DM으로 바로 답변드립니다"),
				directReplyRoomMessage(2001, "ceo", "CEO", "peer", roomID, "질문 있습니다"),
			})
			msg := directReplyIncomingMsg(2001, roomID, "질문 있습니다")
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
				t.Fatalf("HandleMessages: %v", err)
			}
			if got := fx.hub.messages(); len(got) != 0 {
				t.Fatalf("expected suppressed fallback for room %s, got %+v", roomID, got)
			}
			uris := fx.hub.roomRequestURIs()
			if len(uris) == 0 || (!strings.Contains(uris[0], "room_id="+roomID) && !strings.Contains(uris[0], "/api/rooms/"+roomID+"/messages")) {
				t.Fatalf("expected room API hit for %s, got %v", roomID, uris)
			}
		})
	}
}

func TestIsHerdrOperationalStatusText(t *testing.T) {
	tests := []struct {
		text string
		want bool
	}{
		{"", true},
		{"   ", true},
		{"⏳ 접수했습니다 — 백그라운드에서 진행 중입니다.", true},
		{"⏳ [DirectBot] 아직 작업 진행 중입니다. 완료되면 바로 답변 보낼게요.", true},
		{"⚠️ [DirectBot] 터미널(t1)에서 새 응답을 감지하지 못했습니다.", true},
		{"⚠️ [DirectBot] 터미널(t1) 응답 대기 실패: boom", true},
		{"⏳ [DirectBot] 터미널(t1) 응답이 지연되고 있습니다 (시간 초과).", true},
		{"📨 [DirectBot] 메인 세션 작업 중이라 터미널(t1) 입력 대기열에 전달했습니다. 현재 턴이 끝나면 이어서 답변할게요.", true},
		{"⏳ 접수했습니다 — 백그라운드에서 진행 중입니다.\n\n⚠️ [DirectBot] 터미널(t1) 응답 대기 실패: boom", true},
		{"보고서 정리 완료했습니다.", false},
		{"⏳ 접수했습니다 — 백그라운드에서 진행 중입니다.\n\n추가로 실제 답변 내용입니다", false},
		{"NO_REPLY", false},
	}
	for _, tc := range tests {
		if got := isHerdrOperationalStatusText(tc.text); got != tc.want {
			t.Fatalf("isHerdrOperationalStatusText(%q) = %v, want %v", tc.text, got, tc.want)
		}
	}
}

func TestHerdrMessageAfterIncoming(t *testing.T) {
	tests := []struct {
		name     string
		incoming hub.Message
		msg      hub.Message
		want     bool
	}{
		{name: "id mode higher", incoming: hub.Message{ID: 100, SentAt: "2026-12-19T07:00:00.000Z"}, msg: hub.Message{ID: 101, SentAt: "2026-12-19T06:00:00.000Z"}, want: true},
		{name: "id mode equal", incoming: hub.Message{ID: 100}, msg: hub.Message{ID: 100}, want: false},
		{name: "id mode lower despite newer sent_at", incoming: hub.Message{ID: 100, SentAt: "2026-12-19T07:00:00.000Z"}, msg: hub.Message{ID: 99, SentAt: "2026-12-19T08:00:00.000Z"}, want: false},
		{name: "sent_at fallback newer", incoming: hub.Message{SentAt: "2026-12-19T07:00:00.000Z"}, msg: hub.Message{SentAt: "2026-12-19T07:00:00.001Z"}, want: true},
		{name: "sent_at fallback equal", incoming: hub.Message{SentAt: "2026-12-19T07:00:00.000Z"}, msg: hub.Message{SentAt: "2026-12-19T07:00:00.000Z"}, want: true},
		{name: "sent_at fallback older", incoming: hub.Message{SentAt: "2026-12-19T07:00:00.000Z"}, msg: hub.Message{SentAt: "2026-12-19T06:59:59.000Z"}, want: false},
		{name: "no evidence", incoming: hub.Message{SentAt: "2026-12-19T07:00:00.000Z"}, msg: hub.Message{SentAt: ""}, want: false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := herdrMessageAfterIncoming(tc.msg, tc.incoming); got != tc.want {
				t.Fatalf("herdrMessageAfterIncoming(%+v, %+v) = %v, want %v", tc.msg, tc.incoming, got, tc.want)
			}
		})
	}
}

// TestHerdrDirectReplyGuardNoHubIsInert: without a hub client the guard can
// never suppress (it has no broker API to consult).
func TestHerdrDirectReplyGuardNoHubIsInert(t *testing.T) {
	fx := newDirectReplyFixture(t)
	fx.agent.Hub = nil
	if fx.agent.directReplyAlreadySent(context.Background(), directReplyIncomingMsg(1001, "room-main", "보고서 정리해줘")) {
		t.Fatal("guard must be inert without a hub client")
	}
}

// TestHerdrDirectReplyGuardEmptyRoomIsInert: without a reply room (and no
// message id/sent-at evidence) the guard never suppresses.
func TestHerdrDirectReplyGuardEmptyRoomIsInert(t *testing.T) {
	fx := newDirectReplyFixture(t)
	msg := directReplyIncomingMsg(1001, "", "보고서 정리해줘")
	if fx.agent.directReplyAlreadySent(context.Background(), msg) {
		t.Fatal("guard must be inert without a reply room")
	}
	if got := fx.hub.roomRequestURIs(); len(got) != 0 {
		t.Fatalf("expected no room API traffic, got %v", got)
	}
}
