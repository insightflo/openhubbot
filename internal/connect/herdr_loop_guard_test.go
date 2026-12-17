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
		fromID:          "ceo",
		fromKind:        "human",
		roomID:          "direct:loopbot",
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
	ag.armPostTurnBackgroundWatch("ceo", "human", "direct:loopbot", 42, cur, "marker", out, 0, 0)
	if ag.HasBackgroundWatch() {
		t.Fatal("explicit silent outcome must not arm a background watch")
	}

	control := out
	control.silent = false
	ag.armPostTurnBackgroundWatch("ceo", "human", "direct:loopbot", 42, cur, "marker", control, 0, 0)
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

func TestHerdrBgWatch_BotPeerDMNeverArmsOrLeaksFollowups(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-peer-no-arm")
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 봇 DM 응답입니다."},
		)
		return nil
	}

	msg := hub.Message{
		ID:       1301,
		FromID:   "70gey445",
		FromKind: "grokbot",
		RoomID:   "peer:70gey445:uoo2sp7p",
		Text:     "현재 작업 상태 알려줘",
	}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if fx.agent.HasBackgroundWatch() {
		t.Fatal("bot peer: DM must NOT arm bgWatch")
	}
	sent := fx.hub.messages()
	if len(sent) != 1 || sent[0].RoomID != "peer:70gey445:uoo2sp7p" || sent[0].ToID != "70gey445" || sent[0].Text != "초기 봇 DM 응답입니다." {
		t.Fatalf("primary bot peer reply mismatch: %+v", sent)
	}

	// Subsequent internal <hc> worker notifications and local turns must never relay into peer:.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "USER_INPUT", "content": "<hc>worker #6281 completed</hc>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "내부 워커 완료 보고 #6281"},
		map[string]any{"step_index": 5, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>worker #6285 completed</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "내부 워커 완료 보고 #6285"},
	)
	for i := 0; i < 2; i++ {
		if relayed := fx.agent.PollBackgroundFollowup(context.Background()); relayed {
			t.Fatalf("poll %d must not relay follow-up into peer: room", i+1)
		}
	}
	if got := fx.hub.messages(); len(got) != 1 {
		t.Fatalf("subsequent internal turns leaked into peer: room: %+v", got)
	}
}

func TestPollBackgroundFollowupDefensivelyDisarmsPeerAndBotWatches(t *testing.T) {
	tests := []struct {
		name     string
		fromKind string
		roomID   string
	}{
		{name: "peer room watch", fromKind: "", roomID: "peer:botA:loopbot"},
		{name: "bot sender in group room", fromKind: "openbot", roomID: "grp:ops"},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newLoopGuardFixture(t)
			path := "/tmp/herdr-peer-disarm.jsonl"
			cur := loopGuardCursor{path: path, cli: "agy"}
			fx.agent.Transcripts = &loopGuardTracker{
				cursor: cur,
				state: HerdrTranscriptState{
					Found:        true,
					FinalReply:   "internal worker leak candidate",
					NextCursor:   cur,
					FinalEventID: "evt-leak",
				},
			}
			now := time.Now()
			fx.agent.bgWatch = &herdrBgWatch{
				fromID:          "bot-a",
				fromKind:        tc.fromKind,
				roomID:          tc.roomID,
				replyToID:       99,
				cursor:          cur,
				cursorPath:      path,
				turnGen:         0,
				dispatchSeq:     0,
				expiresAt:       now.Add(time.Minute),
				maxExpiresAt:    now.Add(time.Hour),
				relaysLeft:      5,
				holdingActivity: true,
			}

			if relayed := fx.agent.PollBackgroundFollowup(context.Background()); relayed {
				t.Fatal("blocked peer/bot watch must never relay")
			}
			if fx.agent.HasBackgroundWatch() {
				t.Fatal("blocked peer/bot watch must be defensively cleared")
			}
			if got := fx.hub.messages(); len(got) != 0 {
				t.Fatalf("blocked peer/bot watch sent hub messages: %+v", got)
			}
			if joined := strings.Join(fx.logLines(), "\n"); !strings.Contains(joined, "peer_bot_blocked") {
				t.Fatalf("expected peer_bot_blocked clear log, got %q", joined)
			}
		})
	}
}

func TestHerdrBgWatch_InterleavedBotDMPreservesHumanWatch(t *testing.T) {
	tests := []struct {
		name           string
		botReply       string
		wantBotDeliver bool
	}{
		{name: "normal bot reply", botReply: "봇 간 확인 완료입니다.", wantBotDeliver: true},
		{name: "silent NO_REPLY bot turn", botReply: "NO_REPLY", wantBotDeliver: false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newAgyBgTestFixture(t, "cid-interleaved-"+strings.ReplaceAll(tc.name, " ", "-"))
			step := 0
			fx.runner.onSend = func(_ context.Context, _, prompt string) error {
				step++
				uStep := step
				step++
				rStep := step
				reply := "배포 시작했습니다."
				if uStep > 2 {
					reply = tc.botReply
				}
				fx.appendEvents(
					map[string]any{"step_index": uStep, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
					map[string]any{"step_index": rStep, "type": "PLANNER_RESPONSE", "content": reply},
				)
				return nil
			}

			// 1. Human request in direct: arms human bgWatch.
			humanMsg := hub.Message{
				ID:        1401,
				FromID:    "ceo",
				FromAlias: "CEO",
				FromRole:  "human",
				FromKind:  "human",
				RoomID:    "direct:uoo2sp7p",
				Text:      "배포 시작해줘",
			}
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{humanMsg}); err != nil {
				t.Fatalf("human HandleMessages: %v", err)
			}
			if !fx.agent.HasBackgroundWatch() {
				t.Fatal("expected human bgWatch to be armed")
			}

			// 2. Interleaved bot DM in peer: room.
			botMsg := hub.Message{
				ID:       1402,
				FromID:   "70gey445",
				FromKind: "grokbot",
				RoomID:   "peer:70gey445:uoo2sp7p",
				Text:     "작업 공유 확인",
			}
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{botMsg}); err != nil {
				t.Fatalf("bot HandleMessages: %v", err)
			}
			if !fx.agent.HasBackgroundWatch() {
				t.Fatal("human bgWatch must be restored after interleaved bot DM")
			}
			fx.agent.mu.Lock()
			w := fx.agent.bgWatch
			curSeq := fx.agent.dispatchSeq
			fx.agent.mu.Unlock()
			if w == nil || w.fromID != "ceo" || w.roomID != "direct:uoo2sp7p" || w.replyToID != 1401 || w.dispatchSeq != curSeq {
				t.Fatalf("restored bgWatch mismatch: got %+v (dispatchSeq=%d)", w, curSeq)
			}

			wantCountBeforeHC := 1
			if tc.wantBotDeliver {
				wantCountBeforeHC = 2
			}
			sent := fx.hub.messages()
			if len(sent) != wantCountBeforeHC {
				t.Fatalf("hub sends after bot DM = %+v, want %d", sent, wantCountBeforeHC)
			}
			if tc.wantBotDeliver && (sent[1].RoomID != "peer:70gey445:uoo2sp7p" || sent[1].Text != tc.botReply) {
				t.Fatalf("unexpected bot DM reply: %+v", sent[1])
			}

			// 3. Immediate poll must NOT see bot prompt as local_user_input or echo bot reply to human room.
			if relayed := fx.agent.PollBackgroundFollowup(context.Background()); relayed {
				t.Fatal("immediate poll after interleaved bot DM must not echo bot reply")
			}
			if !fx.agent.HasBackgroundWatch() {
				t.Fatal("restored human bgWatch must not be disarmed by the bot DM prompt")
			}
			if got := fx.hub.messages(); len(got) != wantCountBeforeHC {
				t.Fatalf("unexpected hub send on idle poll after bot DM: %+v", got)
			}

			// 4. Subsequent <hc> completion relays ONLY to human direct: room.
			fx.appendEvents(
				map[string]any{"step_index": 10, "type": "USER_INPUT", "content": "<hc>deploy worker finished ok</hc>"},
				map[string]any{"step_index": 11, "type": "PLANNER_RESPONSE", "content": "배포 최종 완료했습니다."},
			)
			if relayed := fx.agent.PollBackgroundFollowup(context.Background()); !relayed {
				t.Fatal("expected restored human bgWatch to relay <hc> completion")
			}
			sent = fx.hub.messages()
			if len(sent) != wantCountBeforeHC+1 {
				t.Fatalf("hub sends after <hc> = %+v, want %d", sent, wantCountBeforeHC+1)
			}
			last := sent[len(sent)-1]
			if last.ToID != "ceo" || last.RoomID != "direct:uoo2sp7p" || last.ReplyToID != 1401 || last.Text != "배포 최종 완료했습니다." {
				t.Fatalf("relayed <hc> message targeted wrong room/sender: %+v", last)
			}
			for _, s := range sent {
				if s.RoomID == "peer:70gey445:uoo2sp7p" && strings.Contains(s.Text, "배포 최종 완료") {
					t.Fatalf("human <hc> completion leaked into peer: room: %+v", s)
				}
				if s.RoomID == "direct:uoo2sp7p" && (s.Text == tc.botReply || strings.Contains(s.Text, "NO_REPLY")) {
					t.Fatalf("bot reply echoed into human direct: room: %+v", s)
				}
			}
		})
	}
}

func TestHerdrBgWatch_QueuedTrailingBotFollowupPreservesHumanTarget(t *testing.T) {
	tests := []struct {
		name           string
		botReply       string
		wantBotDeliver bool
	}{
		{name: "trailing bot normal reply", botReply: "봇 후속 응답입니다.", wantBotDeliver: true},
		{name: "trailing bot silent NO_REPLY", botReply: "NO_REPLY", wantBotDeliver: false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			fx := newAgyBgTestFixture(t, "cid-queued-bot-"+strings.ReplaceAll(tc.name, " ", "-"))
			fx.agent.BusyPolicy = "queue"
			fx.agent.CoalesceSec = 0

			firstPromptStarted := make(chan struct{})
			botQueued := make(chan struct{})
			var sendMu sync.Mutex
			sendCount := 0
			fx.runner.onSend = func(_ context.Context, _, prompt string) error {
				sendMu.Lock()
				sendCount++
				n := sendCount
				sendMu.Unlock()
				if n == 1 {
					close(firstPromptStarted)
					go func(p string) {
						<-botQueued
						fx.appendEvents(
							map[string]any{"step_index": 1, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + p + "\n</USER_REQUEST>"},
							map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "사람 요청 1차 응답"},
						)
					}(prompt)
				} else {
					go func(p string) {
						time.Sleep(15 * time.Millisecond)
						fx.appendEvents(
							map[string]any{"step_index": 3, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + p + "\n</USER_REQUEST>"},
							map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": tc.botReply},
						)
					}(prompt)
				}
				return nil
			}

			humanMsg := hub.Message{
				ID:        1501,
				FromID:    "ceo",
				FromAlias: "CEO",
				FromRole:  "human",
				FromKind:  "human",
				RoomID:    "direct:uoo2sp7p",
				Text:      "빌드 시작해줘",
			}
			botMsg := hub.Message{
				ID:       1502,
				FromID:   "70gey445",
				FromKind: "grokbot",
				RoomID:   "peer:70gey445:uoo2sp7p",
				Text:     "봇 후속 핑",
			}

			d1Done := make(chan error, 1)
			go func() {
				d1Done <- fx.agent.HandleMessages(context.Background(), []hub.Message{humanMsg})
			}()

			<-firstPromptStarted
			if err := fx.agent.HandleMessages(context.Background(), []hub.Message{botMsg}); err != nil {
				t.Fatalf("queued bot HandleMessages: %v", err)
			}
			close(botQueued)

			if err := <-d1Done; err != nil {
				t.Fatalf("human batch HandleMessages: %v", err)
			}

			if !fx.agent.HasBackgroundWatch() {
				t.Fatal("expected human bgWatch to survive trailing queued bot follow-up")
			}
			fx.agent.mu.Lock()
			w := fx.agent.bgWatch
			fx.agent.mu.Unlock()
			if w == nil || w.fromID != "ceo" || w.roomID != "direct:uoo2sp7p" || w.replyToID != 1501 {
				t.Fatalf("queued trailing bot overwrote human bgWatch target: got %+v", w)
			}

			// Idle poll immediately after batch must not disarm or echo bot reply.
			if relayed := fx.agent.PollBackgroundFollowup(context.Background()); relayed {
				t.Fatal("idle poll after queued trailing bot must not echo bot reply")
			}
			if !fx.agent.HasBackgroundWatch() {
				t.Fatal("human bgWatch disarmed unexpectedly on idle poll")
			}

			// Subsequent <hc> completion relays ONLY to the human direct: room.
			fx.appendEvents(
				map[string]any{"step_index": 5, "type": "USER_INPUT", "content": "<hc>build worker green</hc>"},
				map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "빌드 최종 성공했습니다."},
			)
			if relayed := fx.agent.PollBackgroundFollowup(context.Background()); !relayed {
				t.Fatal("expected human bgWatch to relay subsequent <hc> completion")
			}
			sent := fx.hub.messages()
			last := sent[len(sent)-1]
			if last.ToID != "ceo" || last.RoomID != "direct:uoo2sp7p" || last.ReplyToID != 1501 || last.Text != "빌드 최종 성공했습니다." {
				t.Fatalf("relayed message mismatch: got %+v, all=%+v", last, sent)
			}
			wantTotal := 2
			if tc.wantBotDeliver {
				wantTotal = 3
			}
			if len(sent) != wantTotal {
				t.Fatalf("total hub sends = %d (%+v), want %d", len(sent), sent, wantTotal)
			}
		})
	}
}
