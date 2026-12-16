package connect

import (
	"context"
	"encoding/json"
	"errors"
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

func TestIsHerdrSilentReply(t *testing.T) {
	tests := []struct {
		text string
		want bool
	}{
		{"NO_REPLY", true},
		{"no_reply", true},
		{"`NO_REPLY`", true},
		{"(NO_REPLY)", true},
		{"[NO_REPLY]", true},
		{"[SILENT]", true},
		{"SILENT", true},
		{"[무응답]", true},
		{"무응답", true},
		{"[침묵]", true},
		{"침묵", true},
		{"(회신 불필요)", true},
		{"회신 불필요", true},
		{"  NO_REPLY  ", true},
		{"NO_REPLY.", true},
		{"[NO_REPLY]!", true},
		{"", false},
		{"   ", false},
		{"I added a NO_REPLY filter to herdr.go.", false},
		{"NO_REPLY because there is nothing to add", false},
		{"NO_REPLY\nmore prose", false},
		{"more prose\nNO_REPLY", false},
		{"```\nNO_REPLY\n```", false},
		{"~~~\nNO_REPLY\n~~~", false},
		{"`[NO_REPLY]`", false},
		{"((NO_REPLY))", false},
		{"NO_REPLY extra", false},
		{"(회신 불필요) extra", false},
	}
	for _, tc := range tests {
		t.Run(fmt.Sprintf("%q", tc.text), func(t *testing.T) {
			if got := IsHerdrSilentReply(tc.text); got != tc.want {
				t.Fatalf("IsHerdrSilentReply(%q) = %v, want %v", tc.text, got, tc.want)
			}
		})
	}
}

func TestIsHerdrBotPeerMessageClassification(t *testing.T) {
	tests := []struct {
		name string
		msg  hub.Message
		want bool
	}{
		{name: "peer room", msg: hub.Message{RoomID: "peer:botA:botB"}, want: true},
		{name: "non-human role", msg: hub.Message{RoomID: "grp:x", FromRole: "bot"}, want: true},
		{name: "non-human kind", msg: hub.Message{RoomID: "grp:x", FromKind: "openbot"}, want: true},
		{name: "synthetic empty sender remains compatible", msg: hub.Message{RoomID: "grp:x"}, want: false},
		{name: "human role beats peer room", msg: hub.Message{RoomID: "peer:botA:botB", FromRole: "human", FromKind: "peer"}, want: false},
		{name: "system kind is human-shaped", msg: hub.Message{RoomID: "grp:x", FromKind: "system"}, want: false},
		{name: "dashboard sender is human-shaped", msg: hub.Message{RoomID: "grp:x", FromID: "dashboard"}, want: false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := isHerdrBotPeerMessage(tc.msg); got != tc.want {
				t.Fatalf("isHerdrBotPeerMessage(%+v) = %v, want %v", tc.msg, got, tc.want)
			}
		})
	}
}

func TestShouldSuppressHerdrInbound(t *testing.T) {
	warningNoResponse := "⚠️ [t155 런타임 리드] 터미널(t155)에서 새 응답을 감지하지 못했습니다."
	warningWait := "⚠️ [t155] 터미널(t155) 응답 대기 실패: hc wait exploded"
	warningSend := "⚠️ [t155] 터미널(t155) 전송 실패: write failed"
	warningResumeErr := "⚠️ [t155] 자동 재개 실행 실패: boom"
	warningResumeEmpty := "⚠️ [t155] 자동 재개 응답이 비어 있습니다."
	progress := "⏳ [t155] 아직 작업 진행 중입니다 (run_command). 완료되면 바로 답변 보낼게요."
	delayed := "⏳ [t155] 터미널(t155) 응답이 지연되고 있습니다 (시간 초과)."
	busy := "⏳ [t155] 현재 터미널(t155)에서 다른 작업 진행 중이라 바로 받기 어렵습니다. 작업이 끝나면 다시 보내주세요 (바로 보내려면 앞에 !! 또는 !force 입력)."
	queued := "📨 [t155] 메인 세션 작업 중이라 터미널(t155) 입력 대기열에 전달했습니다. 현재 턴이 끝나면 이어서 답변할게요."

	bot := hub.Message{FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:botB"}
	tests := []struct {
		name string
		text string
		want bool
	}{
		{name: "warning no response", text: warningNoResponse, want: true},
		{name: "warning wait failure", text: warningWait, want: true},
		{name: "warning send failure", text: warningSend, want: true},
		{name: "warning resume failure", text: warningResumeErr, want: true},
		{name: "warning resume empty", text: warningResumeEmpty, want: true},
		{name: "progress", text: progress, want: true},
		{name: "delayed", text: delayed, want: true},
		{name: "busy", text: busy, want: true},
		{name: "queued", text: queued, want: true},
		{name: "silent sentinel", text: "NO_REPLY", want: true},
		{name: "coalesced two warnings", text: warningNoResponse + "\n\n" + warningSend, want: true},
		{name: "coalesced warning and silent", text: warningNoResponse + "\n\n" + "[침묵]", want: true},
		{name: "coalesced status and real answer", text: progress + "\n\n실제 작업 결과입니다", want: false},
		{name: "same paragraph real answer", text: progress + "\n실제 작업 결과입니다", want: false},
		{name: "ordinary prose mentioning NO_REPLY", text: "I added a NO_REPLY filter to herdr.go.", want: false},
		{name: "fenced text", text: "```\n" + warningNoResponse + "\n```", want: false},
		{name: "forced bot text", text: "!! " + warningNoResponse, want: false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			m := bot
			m.Text = tc.text
			if got := ShouldSuppressHerdrInbound(m); got != tc.want {
				t.Fatalf("ShouldSuppressHerdrInbound() = %v, want %v", got, tc.want)
			}
		})
	}

	t.Run("attachment is never suppressed", func(t *testing.T) {
		m := bot
		m.Text = "NO_REPLY"
		m.Attachments = []hub.Attachment{{ID: "att-1", Name: "a.txt"}}
		if ShouldSuppressHerdrInbound(m) {
			t.Fatal("attachment-bearing NO_REPLY must not be suppressed")
		}
	})

	t.Run("human CEO shape is never suppressed", func(t *testing.T) {
		m := hub.Message{FromID: "ceo", FromRole: "human", FromKind: "peer", RoomID: "peer:ceo:bot", Text: warningNoResponse}
		if ShouldSuppressHerdrInbound(m) {
			t.Fatal("human-shaped warning text must not be suppressed")
		}
		m.Text = "NO_REPLY"
		if ShouldSuppressHerdrInbound(m) {
			t.Fatal("human-shaped NO_REPLY must not be suppressed")
		}
	})

	t.Run("synthetic empty sender is never suppressed", func(t *testing.T) {
		m := hub.Message{FromID: "synthetic", RoomID: "grp:test", Text: warningNoResponse}
		if ShouldSuppressHerdrInbound(m) {
			t.Fatal("synthetic message with empty role/kind and non-peer room must remain unsuppressed")
		}
	})
}

type loopGuardRunner struct {
	mu        sync.Mutex
	terminal  HcTerminal
	readText  string
	waitErr   error
	waitDelay time.Duration
	sends     []string
	reads     int
}

func newLoopGuardRunner() *loopGuardRunner {
	return &loopGuardRunner{
		terminal: HcTerminal{Address: "t-loop", Name: "LoopBot", Status: "idle", State: "live", Agent: "agy"},
	}
}

func (r *loopGuardRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.terminal, nil
}

func (r *loopGuardRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.reads++
	return r.readText, nil
}

func (r *loopGuardRunner) Send(_ context.Context, _ string, prompt string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.sends = append(r.sends, prompt)
	return nil
}

func (r *loopGuardRunner) Wait(ctx context.Context, _ string, _ time.Duration) error {
	if r.waitDelay > 0 {
		timer := time.NewTimer(r.waitDelay)
		defer timer.Stop()
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-timer.C:
		}
	}
	return r.waitErr
}

func (r *loopGuardRunner) sendCount() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.sends)
}

type loopGuardHub struct {
	client    *hub.Client
	mu        sync.Mutex
	sent      []hub.SendMessageRequest
	delivered []int64
}

func newLoopGuardHub(t *testing.T) *loopGuardHub {
	t.Helper()
	rec := &loopGuardHub{}
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/register":
			fmt.Fprint(w, `{"id":"herdr-loop-peer"}`)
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
		case "/mark-message-delivered":
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			if id, ok := body["id"].(float64); ok {
				rec.mu.Lock()
				rec.delivered = append(rec.delivered, int64(id))
				rec.mu.Unlock()
			}
			fmt.Fprint(w, `{"ok":true}`)
		default:
			fmt.Fprint(w, `{"ok":true}`)
		}
	}))
	t.Cleanup(ts.Close)
	hc := hub.New(config.Config{BrokerURL: ts.URL, Name: "herdr-loop-test", StateDir: t.TempDir()})
	if err := hc.SavePeerID("herdr-loop-peer"); err != nil {
		t.Fatal(err)
	}
	rec.client = hc
	return rec
}

func (r *loopGuardHub) messages() []hub.SendMessageRequest {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]hub.SendMessageRequest, len(r.sent))
	copy(out, r.sent)
	return out
}

func (r *loopGuardHub) deliveredIDs() []int64 {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]int64, len(r.delivered))
	copy(out, r.delivered)
	return out
}

func hasDeliveredID(ids []int64, want int64) bool {
	for _, id := range ids {
		if id == want {
			return true
		}
	}
	return false
}

type loopGuardFixture struct {
	hub    *loopGuardHub
	runner *loopGuardRunner
	agent  *HerdrAgent
	logMu  sync.Mutex
	logs   []string
}

func newLoopGuardFixture(t *testing.T) *loopGuardFixture {
	t.Helper()
	h := newLoopGuardHub(t)
	r := newLoopGuardRunner()
	fx := &loopGuardFixture{hub: h, runner: r}
	fx.agent = &HerdrAgent{
		Hub:                 h.client,
		Runner:              r,
		Terminal:            "t-loop",
		Alias:               "LoopBot",
		CLI:                 "agy",
		BusyPolicy:          "queue",
		ReplyWait:           100 * time.Millisecond,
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

func (f *loopGuardFixture) logLines() []string {
	f.logMu.Lock()
	defer f.logMu.Unlock()
	out := make([]string, len(f.logs))
	copy(out, f.logs)
	return out
}

func TestHandleMessagesSuppressesInboundBotLoopSideEffects(t *testing.T) {
	warning := "⚠️ [t155 런타임 리드] 터미널(t155)에서 새 응답을 감지하지 못했습니다."
	tests := []struct {
		name string
		text string
	}{
		{name: "single warning", text: warning},
		{name: "coalesced warnings", text: warning + "\n\n" + warning},
		{name: "silent sentinel", text: "NO_REPLY"},
	}
	for i, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newLoopGuardFixture(t)
			id := int64(700 + i)
			msg := hub.Message{ID: id, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: tc.text}
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
				t.Fatalf("HandleMessages: %v", err)
			}
			if got := fx.runner.sendCount(); got != 0 {
				t.Fatalf("terminal Send calls = %d, want 0", got)
			}
			if got := fx.hub.messages(); len(got) != 0 {
				t.Fatalf("Hub.SendMessage calls = %+v, want none", got)
			}
			if !hasDeliveredID(fx.hub.deliveredIDs(), id) {
				t.Fatalf("message %d was not marked delivered; delivered=%v", id, fx.hub.deliveredIDs())
			}
			joined := strings.Join(fx.logLines(), "\n")
			if !strings.Contains(joined, "suppress") {
				t.Fatalf("expected concise suppression log, got %q", joined)
			}
		})
	}
}

func TestHandleMessagesDoesNotSuppressGenuineInboundContent(t *testing.T) {
	warning := "⚠️ [t155] 터미널(t155)에서 새 응답을 감지하지 못했습니다."
	progress := "⏳ [t155] 아직 작업 진행 중입니다. 완료되면 바로 답변 보낼게요."
	tests := []struct {
		name string
		msg  hub.Message
	}{
		{
			name: "bot silent sentinel with attachment",
			msg:  hub.Message{ID: 801, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: "NO_REPLY", Attachments: []hub.Attachment{{ID: "att-1", Name: "a.txt"}}},
		},
		{
			name: "human CEO warning shape",
			msg:  hub.Message{ID: 802, FromID: "ceo", FromRole: "human", FromKind: "peer", RoomID: "peer:ceo:loopbot", Text: warning},
		},
		{
			name: "human CEO silent shape",
			msg:  hub.Message{ID: 803, FromID: "ceo", FromRole: "human", FromKind: "peer", RoomID: "peer:ceo:loopbot", Text: "NO_REPLY"},
		},
		{
			name: "coalesced status plus real answer",
			msg:  hub.Message{ID: 804, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: progress + "\n\n실제 작업 결과입니다"},
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newLoopGuardFixture(t)
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{tc.msg}); err != nil {
				t.Fatalf("HandleMessages: %v", err)
			}
			if got := fx.runner.sendCount(); got != 1 {
				t.Fatalf("terminal Send calls = %d, want 1", got)
			}
			if !hasDeliveredID(fx.hub.deliveredIDs(), tc.msg.ID) {
				t.Fatalf("message %d was not marked delivered; delivered=%v", tc.msg.ID, fx.hub.deliveredIDs())
			}
		})
	}
}

func TestDispatchLiveHCSilentReplySuppressedPrimaryTwice(t *testing.T) {
	fx := newLoopGuardFixture(t)
	fx.agent.ReplyRefiner = func(string, string, string) string { return "NO_REPLY" }

	for i := 0; i < 2; i++ {
		msg := hub.Message{ID: int64(900 + i), FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "작업해줘"}
		if err := fx.agent.dispatchLiveHC(context.Background(), msg, fx.runner.terminal, "prompt", "marker", false); err != nil {
			t.Fatalf("dispatchLiveHC turn %d: %v", i+1, err)
		}
	}
	if got := fx.hub.messages(); len(got) != 0 {
		t.Fatalf("silent primary replies must produce zero hub sends, got %+v", got)
	}
	if got := fx.agent.recentReplySnapshot(); len(got) != 0 {
		t.Fatalf("silent replies must not pollute recentReplies: %+v", got)
	}
}

func TestDispatchLiveHCSilentReplySuppressedFollowup(t *testing.T) {
	fx := newLoopGuardFixture(t)
	fx.agent.ReplyRefiner = func(_ string, _ string, marker string) string {
		if marker == "mk-follow" {
			return "NO_REPLY"
		}
		return "real answer"
	}
	fuMsg := hub.Message{ID: 911, FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "후속"}
	fx.agent.pendingFollowups = []herdrFollowup{{msg: fuMsg, prompt: "follow prompt", marker: "mk-follow"}}

	msg := hub.Message{ID: 910, FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "본문"}
	if err := fx.agent.dispatchLiveHC(context.Background(), msg, fx.runner.terminal, "primary prompt", "mk-primary", false); err != nil {
		t.Fatalf("dispatchLiveHC: %v", err)
	}
	sent := fx.hub.messages()
	if len(sent) != 1 || sent[0].Text != "real answer" {
		t.Fatalf("expected only the real primary reply, got %+v", sent)
	}
	for _, s := range sent {
		if strings.Contains(s.Text, "NO_REPLY") || strings.Contains(s.Text, "⚠️") {
			t.Fatalf("silent follow-up leaked or produced fallback: %+v", s)
		}
	}
	if got := fx.agent.recentReplySnapshot(); len(got) != 1 || got[0] != "real answer" {
		t.Fatalf("recentReplies = %+v, want only real answer", got)
	}
}

func TestWaitForLiveReplyDetectsSilentAfterStripAlreadySent(t *testing.T) {
	fx := newLoopGuardFixture(t)
	fx.agent.rememberReply("Earlier real answer")
	fx.agent.ReplyRefiner = func(string, string, string) string {
		return "Earlier real answer\nNO_REPLY"
	}

	out, err := fx.agent.waitForLiveReply(context.Background(), "t-loop", "", "prompt", "marker", 0, nil)
	if err != nil {
		t.Fatalf("waitForLiveReply: %v", err)
	}
	if !out.silent {
		t.Fatalf("screen-scraped stripped NO_REPLY must set outcome.silent: %+v", out)
	}
	if !IsHerdrSilentReply(out.reply) {
		t.Fatalf("outcome.reply = %q, want a clean silent sentinel", out.reply)
	}
}

func TestDispatchLiveHCSilentScreenScrapeSuppressed(t *testing.T) {
	fx := newLoopGuardFixture(t)
	fx.agent.rememberReply("Earlier real answer")
	fx.agent.ReplyRefiner = func(string, string, string) string {
		return "Earlier real answer\nNO_REPLY"
	}
	msg := hub.Message{ID: 920, FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "작업해줘"}
	if err := fx.agent.dispatchLiveHC(context.Background(), msg, fx.runner.terminal, "prompt", "marker", false); err != nil {
		t.Fatalf("dispatchLiveHC: %v", err)
	}
	if got := fx.hub.messages(); len(got) != 0 {
		t.Fatalf("stripped silent screen scrape must produce zero hub sends, got %+v", got)
	}
	if got := fx.agent.recentReplySnapshot(); len(got) != 1 || got[0] != "Earlier real answer" {
		t.Fatalf("recentReplies polluted after silent scrape: %+v", got)
	}
}

type loopGuardCursor struct {
	path string
	cli  string
}

func (c loopGuardCursor) CursorPath() string { return c.path }
func (c loopGuardCursor) CursorCLI() string  { return c.cli }

type loopGuardTracker struct {
	mu     sync.Mutex
	state  HerdrTranscriptState
	cursor any
}

func (t *loopGuardTracker) SnapshotCursor(string, string, string) any {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.cursor
}

func (t *loopGuardTracker) Poll(any, string) HerdrTranscriptState {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.state
}

func (t *loopGuardTracker) AdvanceCursor(cursor any, st HerdrTranscriptState) any {
	if st.NextCursor != nil {
		return st.NextCursor
	}
	return cursor
}

func TestPollBackgroundFollowupSilentReplySuppressed(t *testing.T) {
	fx := newLoopGuardFixture(t)
	path := "/tmp/herdr-loop-transcript.jsonl"
	cur := loopGuardCursor{path: path, cli: "agy"}
	next := loopGuardCursor{path: path, cli: "agy"}
	tracker := &loopGuardTracker{
		cursor: cur,
		state: HerdrTranscriptState{
			Found:        true,
			FinalReply:   "NO_REPLY",
			NextCursor:   next,
			FinalEventID: "evt-silent",
		},
	}
	fx.agent.Transcripts = tracker
	now := time.Now()
	fx.agent.bgWatch = &herdrBgWatch{
		fromID:          "bot-a",
		roomID:          "peer:botA:loopbot",
		replyToID:       42,
		cursor:          cur,
		cursorPath:      path,
		marker:          "prompt marker",
		turnGen:         0,
		dispatchSeq:     0,
		expiresAt:       now.Add(time.Minute),
		maxExpiresAt:    now.Add(time.Hour),
		relaysLeft:      3,
		holdingActivity: true,
	}

	for i := 0; i < 2; i++ {
		if relayed := fx.agent.PollBackgroundFollowup(context.Background()); relayed {
			t.Fatalf("silent background follow-up poll %d must not count as a relay", i+1)
		}
	}
	if got := fx.hub.messages(); len(got) != 0 {
		t.Fatalf("silent background follow-up must produce zero hub sends, got %+v", got)
	}
	if got := fx.agent.recentReplySnapshot(); len(got) != 0 {
		t.Fatalf("silent background follow-up polluted recentReplies: %+v", got)
	}
	fx.agent.mu.Lock()
	w := fx.agent.bgWatch
	holding := w != nil && w.holdingActivity
	fx.agent.mu.Unlock()
	if holding {
		t.Fatal("silent background follow-up must not keep the peer actively working")
	}
}

func TestArmPostTurnBackgroundWatchSkipsExplicitSilentOutcome(t *testing.T) {
	path := "/tmp/herdr-loop-transcript.jsonl"
	cur := loopGuardCursor{path: path, cli: "agy"}
	ag := &HerdrAgent{Transcripts: &loopGuardTracker{cursor: cur}, CLI: "agy"}
	out := herdrWaitOutcome{
		reply:          "NO_REPLY",
		silent:         true,
		nextCursor:     cur,
		cursorAdvanced: true,
		finalEventID:   "evt-1",
		provider:       "agy",
		cursorPath:     path,
	}
	ag.armPostTurnBackgroundWatch("bot-a", "peer:botA:loopbot", 42, cur, "marker", out, 0, 0)
	if ag.HasBackgroundWatch() {
		t.Fatal("explicit silent outcome must not arm a background watch")
	}

	control := out
	control.silent = false
	ag.armPostTurnBackgroundWatch("bot-a", "peer:botA:loopbot", 42, cur, "marker", control, 0, 0)
	if !ag.HasBackgroundWatch() {
		t.Fatal("test control invalid: equivalent non-silent outcome should remain armable")
	}
}

type loopGuardAgyRunner struct {
	reply string
	err   error
}

func (r *loopGuardAgyRunner) RunResume(context.Context, string, string, string) (string, error) {
	return r.reply, r.err
}

func TestDispatchClosedAgySilentAndEmptyReplyGuards(t *testing.T) {
	tests := []struct {
		name         string
		msg          hub.Message
		reply        string
		runErr       error
		wantSends    int
		wantContains string
	}{
		{
			name:      "silent NO_REPLY suppressed for human sender",
			msg:       hub.Message{ID: 1001, FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "run"},
			reply:     "NO_REPLY",
			wantSends: 0,
		},
		{
			name:      "silent Korean sentinel suppressed for bot sender",
			msg:       hub.Message{ID: 1002, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: "run"},
			reply:     "[침묵]",
			wantSends: 0,
		},
		{
			name:      "empty reply suppressed for bot sender",
			msg:       hub.Message{ID: 1003, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: "run"},
			reply:     "",
			wantSends: 0,
		},
		{
			name:         "empty reply fallback preserved for human sender",
			msg:          hub.Message{ID: 1004, FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "run"},
			reply:        "",
			wantSends:    1,
			wantContains: "자동 재개 응답이 비어 있습니다",
		},
		{
			name:         "real execution error remains visible for bot sender",
			msg:          hub.Message{ID: 1005, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: "run"},
			reply:        "",
			runErr:       errors.New("agy exploded"),
			wantSends:    1,
			wantContains: "자동 재개 실행 실패",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newLoopGuardFixture(t)
			fx.agent.AgyRunner = &loopGuardAgyRunner{reply: tc.reply, err: tc.runErr}
			if err := fx.agent.dispatchClosedAgy(context.Background(), tc.msg, "prompt"); err != nil {
				t.Fatalf("dispatchClosedAgy: %v", err)
			}
			sent := fx.hub.messages()
			if len(sent) != tc.wantSends {
				t.Fatalf("hub sends = %+v, want count %d", sent, tc.wantSends)
			}
			if tc.wantContains != "" && !strings.Contains(sent[0].Text, tc.wantContains) {
				t.Fatalf("sent text %q does not contain %q", sent[0].Text, tc.wantContains)
			}
			if IsHerdrSilentReply(tc.reply) {
				if got := fx.agent.recentReplySnapshot(); len(got) != 0 {
					t.Fatalf("silent closed-agy reply polluted recentReplies: %+v", got)
				}
			}
		})
	}
}

func TestDispatchLiveHCEmptyReplyFallbackSuppressedOnlyForBotPeers(t *testing.T) {
	tests := []struct {
		name         string
		msg          hub.Message
		wantSends    int
		wantContains string
	}{
		{
			name:      "bot peer empty reply suppressed",
			msg:       hub.Message{ID: 1101, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: "run"},
			wantSends: 0,
		},
		{
			name:         "human empty reply fallback preserved",
			msg:          hub.Message{ID: 1102, FromID: "ceo", FromRole: "human", RoomID: "direct:ceo", Text: "run"},
			wantSends:    1,
			wantContains: "새 응답을 감지하지 못했습니다",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newLoopGuardFixture(t)
			fx.agent.ReplyRefiner = func(string, string, string) string { return "" }
			if err := fx.agent.dispatchLiveHC(context.Background(), tc.msg, fx.runner.terminal, "prompt", "marker", false); err != nil {
				t.Fatalf("dispatchLiveHC: %v", err)
			}
			sent := fx.hub.messages()
			if len(sent) != tc.wantSends {
				t.Fatalf("hub sends = %+v, want count %d", sent, tc.wantSends)
			}
			if tc.wantContains != "" && !strings.Contains(sent[0].Text, tc.wantContains) {
				t.Fatalf("sent text %q does not contain %q", sent[0].Text, tc.wantContains)
			}
		})
	}
}

func TestDispatchLiveHCWaitErrorFallbackRemainsVisibleForBotPeers(t *testing.T) {
	fx := newLoopGuardFixture(t)
	fx.runner.waitErr = errors.New("hc wait exploded")
	fx.agent.ReplyRefiner = func(string, string, string) string { return "" }
	msg := hub.Message{ID: 1201, FromID: "bot-a", FromKind: "openbot", RoomID: "peer:botA:loopbot", Text: "run"}
	if err := fx.agent.dispatchLiveHC(context.Background(), msg, fx.runner.terminal, "prompt", "marker", false); err != nil {
		t.Fatalf("dispatchLiveHC: %v", err)
	}
	sent := fx.hub.messages()
	if len(sent) != 1 || !strings.Contains(sent[0].Text, "응답 대기 실패") {
		t.Fatalf("real wait error must remain visible for bot peers, got %+v", sent)
	}
}
