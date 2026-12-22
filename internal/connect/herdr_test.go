package connect

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/connect/transcripts"
	"github.com/insightflo/peers-bridge/internal/hub"
)

type herdrSnapshotCall struct {
	cli string
	cwd string
	cid string
}

type waitFlushTracker struct {
	mu         sync.Mutex
	polls      int
	finalAfter int
	finalReply string
	snapshots  []herdrSnapshotCall
}

func (f *waitFlushTracker) SnapshotCursor(cliHint, cwd, conversationID string) any {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.snapshots = append(f.snapshots, herdrSnapshotCall{cli: cliHint, cwd: cwd, cid: conversationID})
	return "cursor"
}

func (f *waitFlushTracker) Poll(_ any, _ string) HerdrTranscriptState {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.polls++
	if f.finalAfter > 0 && f.polls >= f.finalAfter {
		return HerdrTranscriptState{Found: true, FinalReply: f.finalReply, NextCursor: "cursor-final"}
	}
	return HerdrTranscriptState{Found: true, NextCursor: "cursor"}
}

func (f *waitFlushTracker) AdvanceCursor(_ any, st HerdrTranscriptState) any {
	if st.NextCursor != nil {
		return st.NextCursor
	}
	return "cursor"
}

type earlyWaitRunner struct {
	mu        sync.Mutex
	terminal  HcTerminal
	readText  string
	waitDelay time.Duration
	waitErr   error
}

func (r *earlyWaitRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.terminal, nil
}

func (r *earlyWaitRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.readText, nil
}

func (r *earlyWaitRunner) Send(context.Context, string, string) error {
	return nil
}

func (r *earlyWaitRunner) Wait(ctx context.Context, _ string, _ time.Duration) error {
	if r.waitDelay <= 0 {
		return r.waitErr
	}
	timer := time.NewTimer(r.waitDelay)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return r.waitErr
	}
}

func newHerdrWaitTestHub(t *testing.T) *hub.Client {
	t.Helper()
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path == "/register" {
			fmt.Fprint(w, `{"id":"p-test"}`)
			return
		}
		fmt.Fprint(w, `{"ok":true}`)
	}))
	t.Cleanup(ts.Close)
	hc := hub.New(config.Config{BrokerURL: ts.URL, Name: "wait-test", StateDir: t.TempDir()})
	if err := hc.SavePeerID("p-test"); err != nil {
		t.Fatal(err)
	}
	return hc
}

func TestHerdrSnapshotCursorPrefersLiveTerminalCWD(t *testing.T) {
	tests := []struct {
		name       string
		liveCWD    string
		configured string
		want       string
	}{
		{name: "live terminal wins", liveCWD: "/live/peers_bridge", configured: "/stale/dgate", want: "/live/peers_bridge"},
		{name: "configured fallback", liveCWD: "", configured: "/stale/dgate", want: "/stale/dgate"},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			hc := newHerdrWaitTestHub(t)
			runner := &earlyWaitRunner{
				terminal:  HcTerminal{Address: "t-live", Status: "idle", State: "live", Cwd: tc.liveCWD, Agent: "agy"},
				waitDelay: 50 * time.Millisecond,
			}
			tracker := &waitFlushTracker{finalAfter: 1, finalReply: "done"}
			ag := &HerdrAgent{
				Hub:               hc,
				Runner:            runner,
				Terminal:          "t-live",
				Alias:             "Alpha",
				CLI:               "agy",
				Cwd:               tc.configured,
				BusyPolicy:        "queue",
				ReplyWait:         300 * time.Millisecond,
				ReplyPollInterval: 5 * time.Millisecond,
				Transcripts:       tracker,
				ScreenActivityFn:  func(string) bool { return false },
				LiveStatusFn:      func(string) string { return "" },
			}
			if err := ag.HandleMessages(context.Background(), []hub.Message{{ID: 1, FromID: "human", FromRole: "human", RoomID: "r1", Text: "ping"}}); err != nil {
				t.Fatal(err)
			}
			tracker.mu.Lock()
			defer tracker.mu.Unlock()
			if len(tracker.snapshots) != 1 {
				t.Fatalf("SnapshotCursor calls = %d, want 1", len(tracker.snapshots))
			}
			if tracker.snapshots[0].cwd != tc.want {
				t.Fatalf("SnapshotCursor cwd = %q, want %q", tracker.snapshots[0].cwd, tc.want)
			}
		})
	}
}

func TestWaitForLiveReplyCleanWaitCatchesLateTranscriptFlush(t *testing.T) {
	runner := &earlyWaitRunner{
		terminal:  HcTerminal{Address: "t-live", Status: "idle", State: "live"},
		waitDelay: 5 * time.Millisecond,
	}
	tracker := &waitFlushTracker{finalAfter: 2, finalReply: "flushed final reply"}
	ag := &HerdrAgent{
		Runner:            runner,
		ReplyWait:         500 * time.Millisecond,
		ReplyPollInterval: 10 * time.Millisecond,
		Transcripts:       tracker,
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
	}

	out, err := ag.waitForLiveReply(context.Background(), "t-live", "", "prompt", "marker", 0, "cursor")
	if err != nil {
		t.Fatal(err)
	}
	if out.reply != "flushed final reply" {
		t.Fatalf("reply = %q, want flushed final reply (outcome %+v)", out.reply, out)
	}
	if out.timedOut {
		t.Fatalf("clean early hc wait must not time out while time remains: %+v", out)
	}
}

func TestWaitForLiveReplyCleanEarlyWaitWithoutReplyIsNotFalseTimeout(t *testing.T) {
	runner := &earlyWaitRunner{
		terminal:  HcTerminal{Address: "t-live", Status: "idle", State: "live"},
		waitDelay: time.Millisecond,
	}
	tracker := &waitFlushTracker{}
	ag := &HerdrAgent{
		Runner:            runner,
		ReplyWait:         2 * time.Second,
		ReplyPollInterval: 10 * time.Millisecond,
		Transcripts:       tracker,
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
	}

	start := time.Now()
	out, err := ag.waitForLiveReply(context.Background(), "t-live", "", "prompt", "marker", 0, "cursor")
	if err != nil {
		t.Fatal(err)
	}
	if out.timedOut {
		t.Fatalf("clean early hc wait with no reply must not report timeout before deadline: %+v", out)
	}
	if out.reply != "" {
		t.Fatalf("unexpected reply: %q", out.reply)
	}
	if elapsed := time.Since(start); elapsed > 500*time.Millisecond {
		t.Fatalf("idle post-wait settle window was not bounded: elapsed=%s outcome=%+v", elapsed, out)
	}
}

type bgRecordingHub struct {
	client   *hub.Client
	mu       sync.Mutex
	sent     []hub.SendMessageRequest
	failSend bool
}

func newBgRecordingHub(t *testing.T) *bgRecordingHub {
	t.Helper()
	rec := &bgRecordingHub{}
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/register":
			fmt.Fprint(w, `{"id":"p-herdr-bg"}`)
		case "/send-message":
			var req hub.SendMessageRequest
			if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
				w.WriteHeader(http.StatusBadRequest)
				fmt.Fprint(w, `{"error":"bad json"}`)
				return
			}
			rec.mu.Lock()
			rec.sent = append(rec.sent, req)
			fail := rec.failSend
			rec.mu.Unlock()
			if fail {
				w.WriteHeader(http.StatusInternalServerError)
				fmt.Fprint(w, `{"error":"simulated hub outage"}`)
				return
			}
			fmt.Fprint(w, `{"ok":true}`)
		default:
			fmt.Fprint(w, `{"ok":true}`)
		}
	}))
	t.Cleanup(ts.Close)
	hc := hub.New(config.Config{BrokerURL: ts.URL, Name: "herdr-bg-test", StateDir: t.TempDir()})
	if err := hc.SavePeerID("p-herdr-bg"); err != nil {
		t.Fatal(err)
	}
	rec.client = hc
	return rec
}

func (r *bgRecordingHub) messages() []hub.SendMessageRequest {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([]hub.SendMessageRequest, len(r.sent))
	copy(out, r.sent)
	return out
}

func (r *bgRecordingHub) setFailSend(fail bool) {
	r.mu.Lock()
	r.failSend = fail
	r.mu.Unlock()
}

type bgScriptedRunner struct {
	mu       sync.Mutex
	terminal HcTerminal
	readText string
	onSend   func(ctx context.Context, terminal, prompt string) error
	onWait   func(ctx context.Context, terminal string, timeout time.Duration) error
}

func (r *bgScriptedRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.terminal, nil
}

func (r *bgScriptedRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.readText, nil
}

func (r *bgScriptedRunner) Send(ctx context.Context, terminal, prompt string) error {
	r.mu.Lock()
	fn := r.onSend
	r.mu.Unlock()
	if fn != nil {
		return fn(ctx, terminal, prompt)
	}
	return nil
}

func (r *bgScriptedRunner) Wait(ctx context.Context, terminal string, timeout time.Duration) error {
	r.mu.Lock()
	fn := r.onWait
	r.mu.Unlock()
	if fn != nil {
		return fn(ctx, terminal, timeout)
	}
	return nil
}

type agyBgTestFixture struct {
	t       *testing.T
	home    string
	cid     string
	txPath  string
	tracker *transcriptsAdapter
	hub     *bgRecordingHub
	runner  *bgScriptedRunner
	agent   *HerdrAgent
	logMu   sync.Mutex
	logs    []string
}

func newAgyBgTestFixture(t *testing.T, cid string) *agyBgTestFixture {
	t.Helper()
	home := t.TempDir()
	txPath := filepath.Join(home, ".gemini", "antigravity-cli", "brain", cid, ".system_generated", "logs", "transcript.jsonl")
	if err := os.MkdirAll(filepath.Dir(txPath), 0o755); err != nil {
		t.Fatalf("mkdir transcript dir: %v", err)
	}
	if err := os.WriteFile(txPath, nil, 0o644); err != nil {
		t.Fatalf("create transcript file: %v", err)
	}

	f := &agyBgTestFixture{
		t:       t,
		home:    home,
		cid:     cid,
		txPath:  txPath,
		tracker: &transcriptsAdapter{inner: &transcripts.Tracker{HomeDir: home}},
		hub:     newBgRecordingHub(t),
		runner: &bgScriptedRunner{
			terminal: HcTerminal{Address: "t-agy", Status: "idle", State: "live", Agent: "agy"},
		},
	}
	f.agent = &HerdrAgent{
		Hub:               f.hub.client,
		Runner:            f.runner,
		Terminal:          "t-agy",
		Alias:             "AgyBot",
		CLI:               "agy",
		ConversationID:    cid,
		BusyPolicy:        "queue",
		ReplyWait:         500 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		Transcripts:       f.tracker,
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
		Logger: func(line string) {
			f.logMu.Lock()
			f.logs = append(f.logs, line)
			f.logMu.Unlock()
		},
	}
	return f
}

func (f *agyBgTestFixture) appendEvents(records ...map[string]any) {
	f.t.Helper()
	file, err := os.OpenFile(f.txPath, os.O_APPEND|os.O_WRONLY|os.O_CREATE, 0o644)
	if err != nil {
		f.t.Fatalf("open transcript: %v", err)
	}
	defer file.Close()
	for _, rec := range records {
		b, err := json.Marshal(rec)
		if err != nil {
			f.t.Fatalf("marshal event: %v", err)
		}
		if _, err := file.Write(append(b, '\n')); err != nil {
			f.t.Fatalf("write event: %v", err)
		}
	}
}

func (f *agyBgTestFixture) logLines() []string {
	f.logMu.Lock()
	defer f.logMu.Unlock()
	out := make([]string, len(f.logs))
	copy(out, f.logs)
	return out
}

func TestHerdrBgWatch_EndToEndFollowupRelayOnce(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-e2e")
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "알겠습니다, 진행 중입니다"},
		)
		return nil
	}

	msg := hub.Message{ID: 101, FromID: "user-a", FromAlias: "CEO", FromRole: "human", RoomID: "room-42", Text: "배포 돌려줘"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed after initial agy transcript reply")
	}

	sent := fx.hub.messages()
	if len(sent) != 1 || sent[0].Text != "알겠습니다, 진행 중입니다" {
		t.Fatalf("unexpected initial hub sends: %+v", sent)
	}

	// Background task completes via SYSTEM_MESSAGE + tool calls + final reply.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>background build done</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "run_command", "arguments": map[string]any{"CommandLine": "verify"}}}},
		map[string]any{"step_index": 5, "type": "TOOL_RESULT", "content": "ok"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "작업 완료 결과"},
	)

	if relayed := fx.agent.PollBackgroundFollowup(context.Background()); !relayed {
		t.Fatal("expected first PollBackgroundFollowup to relay follow-up reply")
	}
	if relayed := fx.agent.PollBackgroundFollowup(context.Background()); relayed {
		t.Fatal("second PollBackgroundFollowup must not double-send")
	}

	sent = fx.hub.messages()
	if len(sent) != 2 {
		t.Fatalf("total hub sends = %d, want 2 (%+v)", len(sent), sent)
	}
	got := sent[1]
	if got.ToID != "user-a" || got.RoomID != "room-42" || got.ReplyToID != 101 || got.Text != "작업 완료 결과" {
		t.Fatalf("unexpected relayed message: %+v", got)
	}
}

func TestHerdrBgWatch_MultiStageSystemMessageRelays(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-multistage")
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 접수 완료"},
		)
		return nil
	}

	msg := hub.Message{ID: 201, FromID: "user-m", FromRole: "human", RoomID: "room-m", Text: "2단계 작업"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}

	// Stage 1 background follow-up.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>stage 1 complete</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "1단계 결과 완료"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected stage 1 follow-up to relay")
	}

	// Stage 2 background follow-up.
	fx.appendEvents(
		map[string]any{"step_index": 5, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>stage 2 complete</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "read_file"}}},
		map[string]any{"step_index": 7, "type": "TOOL_RESULT", "content": "done"},
		map[string]any{"step_index": 8, "type": "PLANNER_RESPONSE", "content": "2단계 최종 결과 완료"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected stage 2 follow-up to relay")
	}
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("unexpected extra relay after stage 2")
	}

	sent := fx.hub.messages()
	if len(sent) != 3 {
		t.Fatalf("total hub sends = %d, want 3 (%+v)", len(sent), sent)
	}
	wantTexts := []string{"초기 접수 완료", "1단계 결과 완료", "2단계 최종 결과 완료"}
	for i, want := range wantTexts {
		if sent[i].Text != want || sent[i].ToID != "user-m" || sent[i].RoomID != "room-m" || sent[i].ReplyToID != 201 {
			t.Fatalf("sent[%d] = %+v, want text=%q to=user-m room=room-m replyTo=201", i, sent[i], want)
		}
	}
}

func TestHerdrBgWatch_TimeoutStillWorkingFallbackRelaysOnce(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-timeout-fallback")
	fx.agent.ReplyWait = 45 * time.Millisecond
	fx.agent.ReplyPollInterval = 5 * time.Millisecond
	fx.runner.onWait = func(ctx context.Context, _ string, _ time.Duration) error {
		<-ctx.Done()
		return ctx.Err()
	}
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "run_command", "arguments": map[string]any{"CommandLine": "sleep 10"}}}},
		)
		return nil
	}

	msg := hub.Message{ID: 301, FromID: "user-t", FromAlias: "CEO", FromRole: "human", RoomID: "room-t", Text: "오래 걸리는 작업"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed after timeout/still-working fallback")
	}

	sent := fx.hub.messages()
	if len(sent) != 1 || !strings.Contains(sent[0].Text, "완료되면 바로 답변 보낼게요") {
		t.Fatalf("expected still-working timeout notice, got %+v", sent)
	}

	// Still working -> poll must not relay.
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("must not relay while transcript is still working")
	}

	// Real reply lands in transcript.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "TOOL_RESULT", "content": "done"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "타임아웃 이후 실제 최종 결과"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected PollBackgroundFollowup to relay real reply once it lands")
	}
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("second PollBackgroundFollowup must not double-send real reply")
	}

	sent = fx.hub.messages()
	if len(sent) != 2 {
		t.Fatalf("total hub sends = %d, want 2 (%+v)", len(sent), sent)
	}
	if sent[1].ToID != "user-t" || sent[1].RoomID != "room-t" || sent[1].ReplyToID != 301 || sent[1].Text != "타임아웃 이후 실제 최종 결과" {
		t.Fatalf("unexpected delayed relay: %+v", sent[1])
	}
}

func TestHerdrWaitTimedOutClassification(t *testing.T) {
	now := time.Now()
	caseErr := fmt.Errorf("hc wait timed out after 30s")
	tests := []struct {
		name     string
		waitErr  error
		deadline time.Time
		want     bool
	}{
		{name: "clean wait before deadline", waitErr: nil, deadline: now.Add(5 * time.Second), want: false},
		{name: "clean wait after deadline", waitErr: nil, deadline: now.Add(-time.Millisecond), want: true},
		{name: "context deadline exceeded", waitErr: context.DeadlineExceeded, deadline: now.Add(5 * time.Second), want: true},
		{name: "wrapped context deadline exceeded", waitErr: fmt.Errorf("wait: %w", context.DeadlineExceeded), deadline: now.Add(5 * time.Second), want: true},
		{name: "hc wait timeout string", waitErr: caseErr, deadline: now.Add(5 * time.Second), want: true},
		{name: "genuine cli failure before deadline", waitErr: fmt.Errorf("hc wait failed"), deadline: now.Add(5 * time.Second), want: false},
		{name: "genuine cli failure after deadline", waitErr: fmt.Errorf("hc wait failed"), deadline: now.Add(-time.Millisecond), want: true},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := herdrWaitTimedOut(tc.waitErr, tc.deadline); got != tc.want {
				t.Fatalf("herdrWaitTimedOut(%v, closed=%v) = %v, want %v", tc.waitErr, tc.deadline.Before(now), got, tc.want)
			}
		})
	}
}

// TestHerdrBgWatch_WaitTimeoutErrorArmsBgWatch deterministically covers the CI
// race where `hc wait` returns its timeout error while the local deadline has
// not elapsed yet: the outcome must stay a timeout fallback (⏳ + bgWatch) and
// never degrade into a ⚠️ hard failure.
func TestHerdrBgWatch_WaitTimeoutErrorArmsBgWatch(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-timeout-error-arm")
	fx.agent.ReplyWait = 2 * time.Second
	fx.agent.ReplyPollInterval = 5 * time.Millisecond
	fx.runner.onWait = func(_ context.Context, _ string, _ time.Duration) error {
		return context.DeadlineExceeded
	}
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "run_command", "arguments": map[string]any{"CommandLine": "sleep 10"}}}},
		)
		return nil
	}

	msg := hub.Message{ID: 311, FromID: "user-t2", FromAlias: "CEO", FromRole: "human", RoomID: "room-t2", Text: "타임아웃 오류 작업"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}

	sent := fx.hub.messages()
	if len(sent) != 1 {
		t.Fatalf("expected exactly one fallback status, got %+v", sent)
	}
	if strings.Contains(sent[0].Text, "⚠️") || strings.Contains(sent[0].Text, "응답 대기 실패") {
		t.Fatalf("wait timeout must not surface as a hard failure, got %q", sent[0].Text)
	}
	if !strings.Contains(sent[0].Text, "완료되면 바로 답변 보낼게요") {
		t.Fatalf("expected still-working timeout notice, got %q", sent[0].Text)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed when hc wait returns a timeout error")
	}

	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "TOOL_RESULT", "content": "done"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "타임아웃 오류 이후 실제 최종 결과"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected PollBackgroundFollowup to relay the real reply")
	}
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("second PollBackgroundFollowup must not double-send")
	}
	sent = fx.hub.messages()
	if len(sent) != 2 || sent[1].Text != "타임아웃 오류 이후 실제 최종 결과" {
		t.Fatalf("unexpected delayed relay: %+v", sent)
	}
}

// TestHerdrWaitForLiveReplyNonTimeoutErrorStaysHardFailure guards the other
// side of the classification: a genuine `hc wait` failure observed before the
// deadline must stay a hard failure (waitErr set, timedOut false) so callers
// keep surfacing ⚠️ instead of a ⏳ timeout status.
func TestHerdrWaitForLiveReplyNonTimeoutErrorStaysHardFailure(t *testing.T) {
	runner := &bgScriptedRunner{terminal: HcTerminal{Address: "t-hard", Status: "idle", State: "live"}}
	runner.onWait = func(_ context.Context, _ string, _ time.Duration) error {
		return fmt.Errorf("hc wait failed: terminal exploded")
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t-hard",
		Alias:             "AgyHard",
		CLI:               "agy",
		ReplyWait:         2 * time.Second,
		ReplyPollInterval: 5 * time.Millisecond,
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
	}

	out, err := ag.waitForLiveReply(context.Background(), "t-hard", "", "prompt", "marker", 0, nil)
	if err != nil {
		t.Fatalf("waitForLiveReply: %v", err)
	}
	if out.timedOut {
		t.Fatal("genuine non-timeout wait error must not be classified as a timeout")
	}
	if out.waitErr == nil || !strings.Contains(out.waitErr.Error(), "terminal exploded") {
		t.Fatalf("hard wait error must be preserved, got %v", out.waitErr)
	}
	if out.timedOutStillWorking {
		t.Fatal("hard wait error must not degrade into the timeout fallback contract")
	}
}

func TestHerdrBgWatch_PrivacyGuardLocalUserInputDisarms(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-priv-local")
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 응답"},
		)
		return nil
	}

	msg := hub.Message{ID: 401, FromID: "user-p", FromRole: "human", RoomID: "room-p", Text: "원격 요청"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed")
	}

	// Operator types directly in local terminal.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "USER_INPUT", "content": "<USER_REQUEST>\n로컬 터미널 비공개 질문\n</USER_REQUEST>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "로컬 비공개 답변"},
	)

	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("PollBackgroundFollowup must suppress local USER_INPUT turn")
	}
	if fx.agent.HasBackgroundWatch() {
		t.Fatal("bgWatch must be disarmed after local USER_INPUT")
	}
	if got := len(fx.hub.messages()); got != 1 {
		t.Fatalf("expected 0 follow-up hub sends (total=1), got total=%d (%+v)", got, fx.hub.messages())
	}
}

func TestHerdrBgWatch_PrivacyGuardLocalThenPeersFormattedDisarmsBothModes(t *testing.T) {
	t.Run("empty-marker mode", func(t *testing.T) {
		fx := newAgyBgTestFixture(t, "cid-priv-both-empty")
		fx.runner.onSend = func(_ context.Context, _, prompt string) error {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
				map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 응답"},
			)
			return nil
		}

		msg := hub.Message{ID: 501, FromID: "user-p2", FromRole: "human", RoomID: "room-p2", Text: "원격 작업"}
		if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}

		// Local USER_INPUT followed by peers-bridge-formatted USER_INPUT in the same poll.
		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "USER_INPUT", "content": "로컬 비밀 입력"},
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "로컬 답변"},
			map[string]any{"step_index": 5, "type": "USER_INPUT", "content": "[peers-bridge · CEO] 이후 포맷된 입력"},
			map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "절대 유출 금지 답변"},
		)

		if fx.agent.PollBackgroundFollowup(context.Background()) {
			t.Fatal("must not relay when local + peers-bridge USER_INPUT appeared in empty-marker mode")
		}
		if fx.agent.HasBackgroundWatch() {
			t.Fatal("bgWatch must disarm in empty-marker mode")
		}
		if got := len(fx.hub.messages()); got != 1 {
			t.Fatalf("expected 0 follow-up hub sends (total=1), got %d", got)
		}
	})

	t.Run("marker timeout-fallback mode", func(t *testing.T) {
		fx := newAgyBgTestFixture(t, "cid-priv-both-marker")
		fx.agent.ReplyWait = 200 * time.Millisecond
		fx.agent.ReplyPollInterval = 5 * time.Millisecond
		fx.runner.onWait = func(ctx context.Context, _ string, _ time.Duration) error {
			<-ctx.Done()
			return ctx.Err()
		}
		fx.runner.onSend = func(_ context.Context, _, prompt string) error {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
				map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "run_command"}}},
			)
			return nil
		}

		msg := hub.Message{ID: 502, FromID: "user-p3", FromAlias: "CEO", FromRole: "human", RoomID: "room-p3", Text: "타임아웃 원격 작업"}
		if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}
		if !fx.agent.HasBackgroundWatch() {
			t.Fatal("expected marker-mode bgWatch to be armed after timeout/still-working")
		}

		// Local USER_INPUT followed by peers-bridge-formatted USER_INPUT while marker watch is armed.
		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "USER_INPUT", "content": "로컬 중간 개입"},
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "로컬 답변"},
			map[string]any{"step_index": 5, "type": "USER_INPUT", "content": "[peers-bridge · CEO] 타임아웃 원격 작업"},
			map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "절대 유출 금지 마커 답변"},
		)

		if fx.agent.PollBackgroundFollowup(context.Background()) {
			t.Fatal("must not relay when local + peers-bridge USER_INPUT appeared in marker mode")
		}
		if fx.agent.HasBackgroundWatch() {
			t.Fatal("bgWatch must disarm in marker mode")
		}
		if got := len(fx.hub.messages()); got != 1 {
			t.Fatalf("expected 0 follow-up hub sends (total=1), got %d", got)
		}
	})
}

type pathDriftTracker struct {
	mu    sync.Mutex
	state HerdrTranscriptState
}

func (p *pathDriftTracker) SnapshotCursor(_, _, _ string) any {
	return transcripts.Cursor{CLI: "agy", Path: "/tmp/pinned-a/transcript.jsonl"}
}

func (p *pathDriftTracker) Poll(_ any, _ string) HerdrTranscriptState {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.state
}

func (p *pathDriftTracker) AdvanceCursor(cur any, st HerdrTranscriptState) any {
	if st.NextCursor != nil {
		return st.NextCursor
	}
	return cur
}

func TestHerdrBgWatch_PrivacyGuardPathDriftDisarms(t *testing.T) {
	recHub := newBgRecordingHub(t)
	driftTracker := &pathDriftTracker{
		state: HerdrTranscriptState{
			Found:          true,
			FinalReply:     "초기 응답",
			FinalEventID:   "agy:2",
			Provider:       "agy",
			NextCursorPath: "/tmp/pinned-a/transcript.jsonl",
			NextCursor:     transcripts.Cursor{CLI: "agy", Path: "/tmp/pinned-a/transcript.jsonl", LineCount: 2},
		},
	}
	ag := &HerdrAgent{
		Hub:               recHub.client,
		Runner:            &bgScriptedRunner{terminal: HcTerminal{Address: "t-agy", Status: "idle", State: "live", Agent: "agy"}},
		Terminal:          "t-agy",
		Alias:             "AgyDrift",
		CLI:               "agy",
		ReplyWait:         200 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		Transcripts:       driftTracker,
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
	}

	msg := hub.Message{ID: 601, FromID: "user-d", FromRole: "human", RoomID: "room-d", Text: "시작"}
	if err := ag.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !ag.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed")
	}

	// Next poll drifts to a different transcript file path.
	driftTracker.mu.Lock()
	driftTracker.state = HerdrTranscriptState{
		Found:          true,
		FinalReply:     "다른 세션 비밀 답변",
		FinalEventID:   "agy:9",
		Provider:       "agy",
		NextCursorPath: "/tmp/other-session-b/transcript.jsonl",
		NextCursor:     transcripts.Cursor{CLI: "agy", Path: "/tmp/other-session-b/transcript.jsonl", LineCount: 9},
	}
	driftTracker.mu.Unlock()

	if ag.PollBackgroundFollowup(context.Background()) {
		t.Fatal("path drift must suppress relay")
	}
	if ag.HasBackgroundWatch() {
		t.Fatal("path drift must disarm bgWatch")
	}
	if got := len(recHub.messages()); got != 1 {
		t.Fatalf("expected 0 follow-up hub sends (total=1), got %d", got)
	}
}

func TestHerdrBgWatch_ForcedDispatchSeqRaceSafety(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-forced-race")

	d1Started := make(chan struct{})
	d1Release := make(chan struct{})
	d2Started := make(chan struct{})
	d2Release := make(chan struct{})

	var sendMu sync.Mutex
	sendCount := 0
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		sendMu.Lock()
		sendCount++
		call := sendCount
		sendMu.Unlock()

		if call == 1 {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
			)
			close(d1Started)
			<-d1Release
			fx.appendEvents(
				map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "첫 번째 턴 늦은 응답"},
			)
			return nil
		}
		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "USER_INPUT", "content": prompt},
		)
		close(d2Started)
		<-d2Release
		fx.appendEvents(
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "강제 턴 최종 응답"},
		)
		return nil
	}

	term := HcTerminal{Address: "t-agy", Status: "idle", State: "live", Agent: "agy"}
	m1 := hub.Message{ID: 701, FromID: "user-1", FromAlias: "U1", FromRole: "human", RoomID: "room-1", Text: "일반 요청"}
	p1, mk1 := FormatHerdrPrompt(m1, nil)
	d1Done := make(chan error, 1)
	go func() {
		d1Done <- fx.agent.dispatchLiveHC(context.Background(), m1, term, p1, mk1, false)
	}()

	<-d1Started

	// Launch forced !! dispatch while D1 is actively live-dispatching.
	m2 := hub.Message{ID: 702, FromID: "user-2", FromAlias: "U2", FromRole: "human", RoomID: "room-2", Text: "강제 요청"}
	p2, mk2 := FormatHerdrPrompt(m2, nil)
	d2Done := make(chan error, 1)
	go func() {
		d2Done <- fx.agent.dispatchLiveHC(context.Background(), m2, term, p2, mk2, true)
	}()

	<-d2Started

	// Let D1 finish BEFORE D2 finishes.
	close(d1Release)
	if err := <-d1Done; err != nil {
		t.Fatalf("d1 failed: %v", err)
	}

	// D1 must NOT clear dispatchingLive or arm a stale bgWatch while D2 is still running.
	if !fx.agent.isDispatchingLive() {
		t.Fatal("earlier dispatch clobbered dispatchingLive while forced dispatch is still running")
	}
	if fx.agent.HasBackgroundWatch() {
		t.Fatal("earlier dispatch armed a stale bgWatch after forced dispatch incremented dispatchSeq")
	}

	// Now let forced D2 finish cleanly.
	close(d2Release)
	if err := <-d2Done; err != nil {
		t.Fatalf("d2 failed: %v", err)
	}

	if fx.agent.isDispatchingLive() {
		t.Fatal("expected dispatchingLive == false after forced dispatch completes")
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected forced dispatch to arm bgWatch upon completion")
	}

	fx.agent.mu.Lock()
	w := fx.agent.bgWatch
	curSeq := fx.agent.dispatchSeq
	fx.agent.mu.Unlock()
	if w == nil || w.fromID != "user-2" || w.roomID != "room-2" || w.replyToID != 702 || w.dispatchSeq != curSeq {
		t.Fatalf("unexpected bgWatch after forced dispatch: %+v (dispatchSeq=%d)", w, curSeq)
	}
}

func TestHerdrBgWatch_QueuedFollowupTargetsLastTurn(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-queued-last")
	fx.agent.CoalesceSec = 0
	fx.agent.QueueAck = false

	t1InWait := make(chan struct{})
	t2Queued := make(chan struct{})

	var sendMu sync.Mutex
	sendCount := 0
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		sendMu.Lock()
		sendCount++
		call := sendCount
		sendMu.Unlock()

		if call == 1 {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
			)
			go func() {
				<-t2Queued
				fx.appendEvents(
					map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "첫 턴 응답"},
				)
			}()
			close(t1InWait)
			return nil
		}
		// Queued follow-up injected while turn 1 is still running.
		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "USER_INPUT", "content": prompt},
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "후속 턴 응답"},
		)
		return nil
	}

	m1 := hub.Message{ID: 801, FromID: "user-first", FromAlias: "First", FromRole: "human", RoomID: "room-first", Text: "첫 요청"}
	m2 := hub.Message{ID: 802, FromID: "user-last", FromAlias: "Last", FromRole: "human", RoomID: "room-last", Text: "후속 요청"}

	d1Done := make(chan error, 1)
	go func() {
		d1Done <- fx.agent.HandleMessages(context.Background(), []hub.Message{m1})
	}()

	<-t1InWait
	// Inject queued follow-up while turn 1 is live-dispatching.
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{m2}); err != nil {
		t.Fatalf("queued HandleMessages: %v", err)
	}
	close(t2Queued)

	if err := <-d1Done; err != nil {
		t.Fatalf("turn 1+2 HandleMessages: %v", err)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed after queued follow-up turn")
	}

	// Late background completion after turn 2 must target turn 2 (user-last / room-last / 802).
	fx.appendEvents(
		map[string]any{"step_index": 5, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>bg finished</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "마지막 턴 백그라운드 결과"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected PollBackgroundFollowup to relay for queued last turn")
	}

	sent := fx.hub.messages()
	if len(sent) != 3 {
		t.Fatalf("total hub sends = %d, want 3 (%+v)", len(sent), sent)
	}
	last := sent[len(sent)-1]
	if last.ToID != "user-last" || last.RoomID != "room-last" || last.ReplyToID != 802 || last.Text != "마지막 턴 백그라운드 결과" {
		t.Fatalf("bgWatch targeted wrong turn: got %+v, want user-last/room-last/802", last)
	}
}

func TestHerdrBgWatch_NewDispatchClearsWatchBeforeSendAndLogsSupersede(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-clear-before-send")

	step := 0
	watchWasArmedDuringSecondSend := false
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		step++
		if step == 1 {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
				map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "첫 번째 요청 완료"},
			)
			return nil
		}
		watchWasArmedDuringSecondSend = fx.agent.HasBackgroundWatch()
		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "USER_INPUT", "content": prompt},
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "두 번째 요청 완료"},
		)
		return nil
	}

	m1 := hub.Message{ID: 901, FromID: "alice", FromRole: "human", RoomID: "room-a", Text: "1번"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{m1}); err != nil {
		t.Fatalf("first HandleMessages: %v", err)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch armed after first dispatch")
	}

	m2 := hub.Message{ID: 902, FromID: "bob", FromRole: "human", RoomID: "room-b", Text: "2번"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{m2}); err != nil {
		t.Fatalf("second HandleMessages: %v", err)
	}

	if watchWasArmedDuringSecondSend {
		t.Fatal("bgWatch must be cleared strictly BEFORE Runner.Send on new dispatch")
	}

	foundSupersedeLog := false
	for _, line := range fx.logLines() {
		if strings.Contains(line, "superseded background follow-up watch") &&
			strings.Contains(line, "alice/room-a") &&
			strings.Contains(line, "bob/room-b") {
			foundSupersedeLog = true
			break
		}
	}
	if !foundSupersedeLog {
		t.Fatalf("expected supersede log for alice/room-a -> bob/room-b, got logs: %v", fx.logLines())
	}
}

func TestHerdrBgWatch_InterruptAndTTLExpiryClearWatch(t *testing.T) {
	t.Run("Interrupt clears bgWatch", func(t *testing.T) {
		fx := newAgyBgTestFixture(t, "cid-interrupt")
		fx.runner.onSend = func(_ context.Context, _, prompt string) error {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
				map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 응답"},
			)
			return nil
		}

		msg := hub.Message{ID: 1001, FromID: "user-i", FromRole: "human", RoomID: "room-i", Text: "중단 테스트"}
		if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}
		if !fx.agent.HasBackgroundWatch() {
			t.Fatal("expected bgWatch armed")
		}

		fx.agent.Interrupt("operator stop")
		if fx.agent.HasBackgroundWatch() {
			t.Fatal("Interrupt() must clear bgWatch")
		}

		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>late wakeup</SYSTEM_MESSAGE>"},
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "중단 후 결과"},
		)
		if fx.agent.PollBackgroundFollowup(context.Background()) {
			t.Fatal("must not relay after Interrupt()")
		}
		if got := len(fx.hub.messages()); got != 1 {
			t.Fatalf("expected 0 follow-up sends after Interrupt, got total=%d", got)
		}
	})

	t.Run("BgWatchTTL expiry clears bgWatch", func(t *testing.T) {
		fx := newAgyBgTestFixture(t, "cid-ttl-expiry")
		fx.agent.BgWatchTTL = 15 * time.Millisecond
		fx.runner.onSend = func(_ context.Context, _, prompt string) error {
			fx.appendEvents(
				map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
				map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 응답"},
			)
			return nil
		}

		msg := hub.Message{ID: 1002, FromID: "user-ttl", FromRole: "human", RoomID: "room-ttl", Text: "만료 테스트"}
		if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}
		if !fx.agent.HasBackgroundWatch() {
			t.Fatal("expected bgWatch armed")
		}

		time.Sleep(35 * time.Millisecond)

		fx.appendEvents(
			map[string]any{"step_index": 3, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>late after ttl</SYSTEM_MESSAGE>"},
			map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "만료 후 결과"},
		)
		if fx.agent.PollBackgroundFollowup(context.Background()) {
			t.Fatal("must not relay after BgWatchTTL expiry")
		}
		if fx.agent.HasBackgroundWatch() {
			t.Fatal("expired bgWatch must be cleared on poll")
		}
		if got := len(fx.hub.messages()); got != 1 {
			t.Fatalf("expected 0 follow-up sends after TTL expiry, got total=%d", got)
		}
	})
}

func TestHerdrBgWatch_SendErrorRetryCapStopsAfterTwoFailures(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-retry-cap")
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 응답"},
		)
		return nil
	}

	msg := hub.Message{ID: 1101, FromID: "user-r", FromRole: "human", RoomID: "room-r", Text: "재시도 제한 테스트"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}

	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>done</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "전송 실패 테스트 응답"},
	)

	// Simulate hub failure on /send-message.
	fx.hub.setFailSend(true)

	// Failure #1: retries next poll (cursor unchanged).
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected PollBackgroundFollowup == false on send error #1")
	}
	// Failure #2: hits DefaultHerdrBgWatchMaxSendRetries (2) and advances cursor.
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected PollBackgroundFollowup == false on send error #2")
	}

	// Recover hub; poll #3 must NOT retry the capped event a third time.
	fx.hub.setFailSend(false)
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("capped event must not be retried after 2 failures")
	}

	sent := fx.hub.messages()
	// 1 initial reply + 2 failed relay attempts for the same event = 3 total requests.
	if len(sent) != 3 {
		t.Fatalf("hub /send-message attempts = %d, want 3 (1 initial + 2 capped retries): %+v", len(sent), sent)
	}

	// Subsequent fresh follow-up event should still relay cleanly once hub recovered.
	fx.appendEvents(
		map[string]any{"step_index": 5, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>next done</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "복구 후 다음 응답"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected fresh event after retry cap to relay once hub recovered")
	}
	sent = fx.hub.messages()
	if len(sent) != 4 || sent[3].Text != "복구 후 다음 응답" {
		t.Fatalf("unexpected post-recovery hub sends: %+v", sent)
	}
}

type slowSubprocessRunner struct {
	mu        sync.Mutex
	terminal  HcTerminal
	readDelay time.Duration
	findDelay time.Duration
	waitDelay time.Duration
	readCalls int
	findCalls int
}

func (r *slowSubprocessRunner) Find(_ context.Context, _ string) (HcTerminal, error) {
	r.mu.Lock()
	r.findCalls++
	d := r.findDelay
	term := r.terminal
	r.mu.Unlock()
	if d > 0 {
		time.Sleep(d)
	}
	return term, nil
}

func (r *slowSubprocessRunner) Read(_ context.Context, _ string, _ int) (string, error) {
	r.mu.Lock()
	r.readCalls++
	d := r.readDelay
	r.mu.Unlock()
	if d > 0 {
		time.Sleep(d)
	}
	return "", nil
}

func (r *slowSubprocessRunner) Send(context.Context, string, string) error { return nil }

func (r *slowSubprocessRunner) Wait(ctx context.Context, _ string, _ time.Duration) error {
	if r.waitDelay <= 0 {
		return nil
	}
	timer := time.NewTimer(r.waitDelay)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

type stagedFlushTracker struct {
	mu           sync.Mutex
	polls        int
	turnStartAt  int
	finalReplyAt int
	finalReply   string
}

func (f *stagedFlushTracker) SnapshotCursor(_, _, _ string) any {
	return transcripts.Cursor{CLI: "agy", Path: "/tmp/staged/transcript.jsonl"}
}

func (f *stagedFlushTracker) Poll(_ any, _ string) HerdrTranscriptState {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.polls++
	st := HerdrTranscriptState{
		Found:          true,
		Provider:       "agy",
		NextCursorPath: "/tmp/staged/transcript.jsonl",
		NextCursor:     transcripts.Cursor{CLI: "agy", Path: "/tmp/staged/transcript.jsonl", LineCount: f.polls},
	}
	if f.turnStartAt > 0 && f.polls >= f.turnStartAt {
		st.TurnStarted = true
	}
	if f.finalReplyAt > 0 && f.polls >= f.finalReplyAt {
		st.TurnStarted = true
		st.FinalReply = f.finalReply
		st.FinalEventID = "agy:3780"
	}
	return st
}

func (f *stagedFlushTracker) AdvanceCursor(_ any, st HerdrTranscriptState) any {
	if st.NextCursor != nil {
		return st.NextCursor
	}
	return transcripts.Cursor{CLI: "agy", Path: "/tmp/staged/transcript.jsonl"}
}

func TestWaitForLiveReplyPostWaitSkipsSlowHcSubprocessesAndRequiresMinPolls(t *testing.T) {
	// Production default poll interval (500ms) must enforce at least 15s settle grace.
	prodAg := &HerdrAgent{}
	if got := prodAg.postWaitSettleGrace(500 * time.Millisecond); got < DefaultHerdrPostWaitSettleGrace {
		t.Fatalf("prod postWaitSettleGrace(500ms) = %s, want >= %s", got, DefaultHerdrPostWaitSettleGrace)
	}

	runner := &slowSubprocessRunner{
		terminal:  HcTerminal{Address: "t4kw", Status: "idle", State: "live", Agent: "agy"},
		readDelay: 60 * time.Millisecond,
		findDelay: 60 * time.Millisecond,
		waitDelay: 2 * time.Millisecond,
	}
	// Poll #1 happens on waitDone; polls #2..#4 are in postWaitMode; poll #5 flushes TurnStarted+FinalReply.
	tracker := &stagedFlushTracker{
		turnStartAt:  4,
		finalReplyAt: 5,
		finalReply:   "네, 앞으로 허더라고 부를게요",
	}
	ag := &HerdrAgent{
		Runner:              runner,
		ReplyWait:           2 * time.Second,
		ReplyPollInterval:   5 * time.Millisecond,
		PostWaitSettleGrace: 20 * time.Millisecond,
		Transcripts:         tracker,
		ScreenActivityFn:    func(string) bool { return false },
		LiveStatusFn:        func(string) string { return "" },
	}

	cur := tracker.SnapshotCursor("agy", "", "")
	out, err := ag.waitForLiveReply(context.Background(), "t4kw", "", "[peers-bridge · CEO] 허더", "[peers-bridge · CEO]", 0, cur)
	if err != nil {
		t.Fatal(err)
	}
	if out.reply != "네, 앞으로 허더라고 부를게요" || out.timedOut {
		t.Fatalf("expected flushed reply without timeout, got %+v", out)
	}
	runner.mu.Lock()
	reads, finds := runner.readCalls, runner.findCalls
	runner.mu.Unlock()
	// Only the single Read right when hc wait returned; ZERO per-tick Find/Read during postWaitMode!
	if reads > 1 || finds > 0 {
		t.Fatalf("postWaitMode ran redundant hc subprocesses while transcript was found: reads=%d finds=%d", reads, finds)
	}
}

func TestHerdrBgWatch_ArmsOnCleanEmptySettleAndRelaysLateFlush(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-2520-empty-settle")
	fx.agent.ReplyWait = 500 * time.Millisecond
	fx.agent.ReplyPollInterval = 5 * time.Millisecond
	fx.agent.PostWaitSettleGrace = 25 * time.Millisecond

	var sentPrompt string
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		sentPrompt = prompt
		// Simulate L3780 NOT flushed yet when hc wait exits cleanly!
		return nil
	}
	fx.runner.onWait = func(_ context.Context, _ string, _ time.Duration) error {
		return nil
	}

	msg := hub.Message{ID: 2519, FromID: "ceo", FromAlias: "CEO", FromRole: "human", RoomID: "room-main", Text: "허더 응답 테스트"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}

	sent := fx.hub.messages()
	if len(sent) != 1 || !strings.Contains(sent[0].Text, "새 응답을 감지하지 못했습니다") {
		t.Fatalf("expected existing empty-settle fallback text contract, got %+v", sent)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to be armed after empty clean-settle fallback")
	}

	// Late flush arrives 2s later in production -> relayed by bgWatch!
	fx.appendEvents(
		map[string]any{"step_index": 3777, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + sentPrompt + "\n</USER_REQUEST>"},
		map[string]any{"step_index": 3780, "type": "PLANNER_RESPONSE", "content": "지연 플러시된 최종 답변입니다"},
	)

	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected PollBackgroundFollowup to relay late-flushed reply after empty clean-settle")
	}
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("second PollBackgroundFollowup must not double-send")
	}

	sent = fx.hub.messages()
	if len(sent) != 2 || sent[1].Text != "지연 플러시된 최종 답변입니다" || sent[1].ToID != "ceo" || sent[1].ReplyToID != 2519 {
		t.Fatalf("unexpected relayed messages: %+v", sent)
	}
}

func TestHerdrBgWatch_AutomatedSystemUserInputRelaysWhileRealLocalDisarms(t *testing.T) {
	fx := newAgyBgTestFixture(t, "cid-auto-vs-local")
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 접수 완료"},
		)
		return nil
	}

	msg := hub.Message{ID: 3001, FromID: "ceo", FromRole: "human", RoomID: "room-auto", Text: "병렬 워커 돌려줘"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("expected bgWatch armed")
	}

	// (1) hc worker notification recorded as USER_INPUT must NOT disarm bgWatch.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "USER_INPUT", "content": "<USER_REQUEST>\n<hc>t8q8 exited with code 0</hc>\n</USER_REQUEST>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "content": "워커 t8q8 완료 결과"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected follow-up after <hc> USER_INPUT to relay")
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("bgWatch must stay armed after <hc> USER_INPUT relay")
	}

	// (2) dgate wakeup recorded as USER_INPUT must NOT disarm bgWatch.
	fx.appendEvents(
		map[string]any{"step_index": 5, "type": "USER_INPUT", "content": "[dgate 병렬 배차 깨우기]\n검증 시작"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "dgate 후속 결과"},
	)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected follow-up after [dgate ...] USER_INPUT to relay")
	}
	if !fx.agent.HasBackgroundWatch() {
		t.Fatal("bgWatch must stay armed after [dgate ...] USER_INPUT relay")
	}

	// (3) Genuine local keyboard input MUST still disarm immediately and log reason.
	fx.appendEvents(
		map[string]any{"step_index": 7, "type": "USER_INPUT", "content": "로컬에서 직접 친 비밀 질문"},
		map[string]any{"step_index": 8, "type": "PLANNER_RESPONSE", "content": "절대 유출 금지"},
	)
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("real local input must NOT relay")
	}
	if fx.agent.HasBackgroundWatch() {
		t.Fatal("real local input must disarm bgWatch")
	}

	sent := fx.hub.messages()
	if len(sent) != 3 || sent[1].Text != "워커 t8q8 완료 결과" || sent[2].Text != "dgate 후속 결과" {
		t.Fatalf("unexpected hub sends: %+v", sent)
	}

	foundClearLog := false
	for _, ln := range fx.logLines() {
		if strings.Contains(ln, "[herdr-bgwatch] cleared alias=AgyBot reason=local_user_input") {
			foundClearLog = true
			break
		}
	}
	if !foundClearLog {
		t.Fatalf("expected clearWatch log with reason=local_user_input, got logs: %v", fx.logLines())
	}
}

func TestHerdrBgWatch_SlidingTTLHardCeilingAndClearReasonLogs(t *testing.T) {
	if DefaultHerdrBgWatchMaxRelays != 40 {
		t.Fatalf("DefaultHerdrBgWatchMaxRelays = %d, want 40", DefaultHerdrBgWatchMaxRelays)
	}
	if DefaultHerdrBgWatchMaxDuration != 6*time.Hour {
		t.Fatalf("DefaultHerdrBgWatchMaxDuration = %s, want 6h", DefaultHerdrBgWatchMaxDuration)
	}

	fx := newAgyBgTestFixture(t, "cid-sliding-ttl")
	// Margins are deliberately wide: the assertions below only hold while the
	// sliding TTL sits strictly between "past the initial TTL" (checked at the
	// second poll) and "poll1 + TTL" (the refreshed window), so both phases get
	// ~250ms of scheduler/race-detector slack instead of a ~90ms sliver.
	fx.agent.BgWatchTTL = 550 * time.Millisecond
	fx.agent.BgWatchMaxDuration = 1000 * time.Millisecond
	fx.runner.onSend = func(_ context.Context, _, prompt string) error {
		fx.appendEvents(
			map[string]any{"step_index": 1, "type": "USER_INPUT", "content": prompt},
			map[string]any{"step_index": 2, "type": "PLANNER_RESPONSE", "content": "초기 응답"},
		)
		return nil
	}

	msg := hub.Message{ID: 4001, FromID: "ceo", FromRole: "human", RoomID: "room-ttl", Text: "긴 작업"}
	if err := fx.agent.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}

	// Append the progress events before sleeping so transcript file I/O never
	// lands between the sleep and the poll. Active progress at ~300ms refreshes
	// the sliding 550ms TTL, well inside the initial 550ms window.
	fx.appendEvents(
		map[string]any{"step_index": 3, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>running</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 4, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "run_command"}}},
	)
	time.Sleep(300 * time.Millisecond)
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("must not relay while still working")
	}

	// At ~600ms total: past the initial 550ms TTL (proves the slide mattered),
	// still inside the refreshed window (~850ms) and the 1000ms ceiling -> relays!
	fx.appendEvents(
		map[string]any{"step_index": 5, "type": "TOOL_RESULT", "content": "ok"},
		map[string]any{"step_index": 6, "type": "PLANNER_RESPONSE", "content": "슬라이딩 TTL 연장 후 결과"},
	)
	time.Sleep(300 * time.Millisecond)
	if !fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected relay to succeed past initial TTL thanks to sliding refresh")
	}

	// Wait past the 1000ms hard ceiling (~1200ms total the relay cannot push
	// out) -> must expire and log reason=expired.
	time.Sleep(600 * time.Millisecond)
	if fx.agent.PollBackgroundFollowup(context.Background()) {
		t.Fatal("must not relay past hard max duration ceiling")
	}
	if fx.agent.HasBackgroundWatch() {
		t.Fatal("bgWatch must be cleared after hard max duration ceiling")
	}

	foundExpired := false
	for _, ln := range fx.logLines() {
		if strings.Contains(ln, "[herdr-bgwatch] cleared alias=AgyBot reason=expired") {
			foundExpired = true
			break
		}
	}
	if !foundExpired {
		t.Fatalf("expected [herdr-bgwatch] cleared reason=expired log, got %v", fx.logLines())
	}
}

func TestHerdrBgWatch_SupportsNonAgyCLIs(t *testing.T) {
	home := t.TempDir()
	projDir := filepath.Join(home, "work", "claude-proj")
	if err := os.MkdirAll(projDir, 0o755); err != nil {
		t.Fatal(err)
	}
	// Mirror Claude project slug encoding (non-alphanumeric replaced with '-').
	normProj := projDir
	if real, err := filepath.EvalSymlinks(projDir); err == nil && real != "" {
		normProj = filepath.Clean(real)
	}
	var slugBuf strings.Builder
	for _, r := range normProj {
		if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || r == '_' || r == '-' {
			slugBuf.WriteRune(r)
		} else {
			slugBuf.WriteByte('-')
		}
	}
	claudePath := filepath.Join(home, ".claude", "projects", slugBuf.String(), "sess-claude-bg.jsonl")
	if err := os.MkdirAll(filepath.Dir(claudePath), 0o755); err != nil {
		t.Fatal(err)
	}
	appendClaude := func(recs ...map[string]any) {
		t.Helper()
		f, err := os.OpenFile(claudePath, os.O_APPEND|os.O_WRONLY|os.O_CREATE, 0o644)
		if err != nil {
			t.Fatal(err)
		}
		defer f.Close()
		for _, rec := range recs {
			b, _ := json.Marshal(rec)
			_, _ = f.Write(append(b, '\n'))
		}
	}
	appendClaude(map[string]any{"type": "session-owner", "sessionId": "sess-claude-bg"})

	recHub := newBgRecordingHub(t)
	runner := &bgScriptedRunner{
		terminal: HcTerminal{Address: "t-claude", Status: "idle", State: "live", Cwd: projDir, Agent: "claude"},
	}
	runner.onSend = func(_ context.Context, _, prompt string) error {
		appendClaude(
			map[string]any{"type": "user", "message": map[string]any{"role": "user", "content": prompt}},
			map[string]any{"type": "assistant", "uuid": "c1", "isSidechain": false, "message": map[string]any{
				"role": "assistant", "stop_reason": "end_turn",
				"content": []any{map[string]any{"type": "text", "text": "클로드 1차 응답"}},
			}},
		)
		return nil
	}

	var logs []string
	var logMu sync.Mutex
	ag := &HerdrAgent{
		Hub:               recHub.client,
		Runner:            runner,
		Terminal:          "t-claude",
		Alias:             "ClaudeBot",
		CLI:               "claude",
		Cwd:               projDir,
		ConversationID:    "sess-claude-bg",
		BusyPolicy:        "queue",
		ReplyWait:         500 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		Transcripts:       &transcriptsAdapter{inner: &transcripts.Tracker{HomeDir: home}},
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
		Logger: func(s string) {
			logMu.Lock()
			logs = append(logs, s)
			logMu.Unlock()
		},
	}

	msg := hub.Message{ID: 5001, FromID: "ceo", FromRole: "human", RoomID: "room-c", Text: "클로드 백그라운드 테스트"}
	if err := ag.HandleMessages(context.Background(), []hub.Message{msg}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !ag.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to arm for claude CLI (not agy-only)")
	}

	// Follow-up assistant reply arrives in Claude transcript.
	appendClaude(map[string]any{
		"type": "assistant", "uuid": "c2", "isSidechain": false,
		"message": map[string]any{
			"role": "assistant", "stop_reason": "end_turn",
			"content": []any{map[string]any{"type": "text", "text": "클로드 백그라운드 후속 완료"}},
		},
	})
	if !ag.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected claude bgWatch follow-up to relay")
	}

	sent := recHub.messages()
	if len(sent) != 2 || sent[1].Text != "클로드 백그라운드 후속 완료" {
		t.Fatalf("unexpected claude hub sends: %+v", sent)
	}

	// Real local human input in Claude transcript must disarm and log.
	appendClaude(
		map[string]any{"type": "user", "message": map[string]any{"role": "user", "content": "로컬 클로드 비밀 질문"}},
		map[string]any{"type": "assistant", "uuid": "c3", "isSidechain": false, "message": map[string]any{
			"role": "assistant", "stop_reason": "end_turn",
			"content": []any{map[string]any{"type": "text", "text": "유출 금지"}},
		}},
	)
	if ag.PollBackgroundFollowup(context.Background()) {
		t.Fatal("claude local user input must suppress relay")
	}
	if ag.HasBackgroundWatch() {
		t.Fatal("claude local user input must disarm bgWatch")
	}
	logMu.Lock()
	gotLogs := append([]string(nil), logs...)
	logMu.Unlock()
	foundClear := false
	for _, ln := range gotLogs {
		if strings.Contains(ln, "[herdr-bgwatch] cleared alias=ClaudeBot reason=local_user_input") {
			foundClear = true
			break
		}
	}
	if !foundClear {
		t.Fatalf("expected claude clearWatch log, got %v", gotLogs)
	}
}

type staticReadRunner struct {
	terminal HcTerminal
	readText string
}

func (r *staticReadRunner) Find(context.Context, string) (HcTerminal, error) {
	return r.terminal, nil
}

func (r *staticReadRunner) Read(context.Context, string, int) (string, error) {
	return r.readText, nil
}

func (r *staticReadRunner) Send(context.Context, string, string) error { return nil }

func TestFormatChatFriendlyReply(t *testing.T) {
	tests := []struct {
		name string
		in   string
		want string
	}{
		{
			name: "file link collapsed to label while https survives",
			in:   "[보고서](file:///Users/kwak/Projects/report.md) 확인\nhttps://example.com/a 링크 유지",
			want: "보고서 확인\nhttps://example.com/a 링크 유지",
		},
		{
			name: "in-body headings stripped, leading title preserved",
			in:   "## 제목\n\n### 소제목\n본문\n#### 세부\n끝",
			want: "## 제목\n\n소제목\n본문\n세부\n끝",
		},
		{
			name: "extra blank lines collapsed",
			in:   "첫 줄\n\n\n\n둘째 줄\n\n\n셋째 줄",
			want: "첫 줄\n\n둘째 줄\n\n셋째 줄",
		},
		{
			name: "fenced code untouched",
			in:   "### 안내\n```bash\n# comment\n[링크](file:///tmp/x.md)\n\n\n\n### not a heading\n```\n### after\n",
			want: "### 안내\n```bash\n# comment\n[링크](file:///tmp/x.md)\n\n\n\n### not a heading\n```\nafter\n",
		},
		{
			name: "empty untouched",
			in:   "",
			want: "",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			if got := FormatChatFriendlyReply(tc.in); got != tc.want {
				t.Fatalf("FormatChatFriendlyReply mismatch:\ngot:  %q\nwant: %q", got, tc.want)
			}
		})
	}
}

func TestFormatOutcomeFallbackSanitizesAndSuppressesDuplicateAck(t *testing.T) {
	ag := &HerdrAgent{Alias: "Alpha", Terminal: "t4kw"}
	ctx := context.Background()

	stillWorking := herdrWaitOutcome{
		stillWorking: true,
		liveDetail:   "Running (set -e G1_FORK=1 dg wrap --brief-file .herdr/briefs/x.md)",
	}
	msg := ag.formatOutcomeFallback(ctx, "t4kw", stillWorking)
	if !strings.Contains(msg, "아직 작업 진행 중입니다") {
		t.Fatalf("still-working fallback = %q", msg)
	}
	if !strings.Contains(msg, "작업 실행 중") {
		t.Fatalf("live detail not sanitized: %q", msg)
	}
	for _, leaked := range []string{"set -e", "dg wrap", "--brief-file", ".herdr/"} {
		if strings.Contains(msg, leaked) {
			t.Fatalf("fallback leaked %q: %q", leaked, msg)
		}
	}

	timedOut := herdrWaitOutcome{timedOut: true}
	if msg := ag.formatOutcomeFallback(ctx, "t4kw", timedOut); !strings.Contains(msg, "응답이 지연되고 있습니다") {
		t.Fatalf("plain timeout fallback = %q", msg)
	}
	noResponse := herdrWaitOutcome{}
	if msg := ag.formatOutcomeFallback(ctx, "t4kw", noResponse); !strings.Contains(msg, "새 응답을 감지하지 못했습니다") {
		t.Fatalf("no-response fallback = %q", msg)
	}

	// Once an instant ack was posted, duplicate ⏳ statuses are suppressed...
	ackCtx, ackState := WithAsyncAckState(ctx)
	ackState.MarkSent()
	if msg := ag.formatOutcomeFallback(ackCtx, "t4kw", stillWorking); msg != "" {
		t.Fatalf("still-working fallback must be suppressed after ack, got %q", msg)
	}
	if msg := ag.formatOutcomeFallback(ackCtx, "t4kw", timedOut); msg != "" {
		t.Fatalf("plain timeout fallback must be suppressed after ack, got %q", msg)
	}
	// ...but real ⚠️ errors stay visible.
	waitErr := herdrWaitOutcome{waitErr: fmt.Errorf("hc wait failed")}
	if msg := ag.formatOutcomeFallback(ackCtx, "t4kw", waitErr); !strings.Contains(msg, "⚠️") || !strings.Contains(msg, "응답 대기 실패") {
		t.Fatalf("wait-error fallback must survive ack suppression, got %q", msg)
	}
	if msg := ag.formatOutcomeFallback(ackCtx, "t4kw", noResponse); !strings.Contains(msg, "⚠️") || !strings.Contains(msg, "새 응답을 감지하지 못했습니다") {
		t.Fatalf("no-response ⚠️ fallback must survive ack suppression, got %q", msg)
	}
}

func TestWaitForLiveReplyKeepsStableReplyWhenTerminalBusy(t *testing.T) {
	runner := &staticReadRunner{
		terminal: HcTerminal{Address: "t4kw", Status: "running", State: "live"},
		readText: "네, 말씀하세요! 대기하고 있습니다.",
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t4kw",
		ReplyWait:         300 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		Transcripts:       &waitFlushTracker{},
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  transcripts.ScreenHasForegroundActivity,
		LiveStatusFn:      transcripts.ExtractHcLiveStatus,
	}

	out, err := ag.waitForLiveReply(context.Background(), "t4kw", "", "prompt", "marker", 0, "cursor")
	if err != nil {
		t.Fatal(err)
	}
	if strings.TrimSpace(out.reply) == "" {
		t.Fatalf("busy terminal silently discarded a stable reply: %+v", out)
	}
	if !strings.Contains(out.reply, "대기하고 있습니다") {
		t.Fatalf("unexpected reply: %q", out.reply)
	}
	if out.timedOut {
		t.Fatalf("stable reply must not be reported as timeout: %+v", out)
	}
}

func TestWaitForLiveReplyIgnoresBashEchoLine(t *testing.T) {
	runner := &staticReadRunner{
		terminal: HcTerminal{Address: "t4kw", Status: "running", State: "live"},
		readText: "> [peers-bridge · CEO] 잠깐만.\n" +
			"네, 말씀하세요! 대기하고 있습니다.\n" +
			"● Running (set -e G1_FORK=1 dg wrap --brief-file .herdr/briefs/x.md)\n",
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t4kw",
		ReplyWait:         300 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  transcripts.ScreenHasForegroundActivity,
		LiveStatusFn:      transcripts.ExtractHcLiveStatus,
	}

	// No transcript tracker at all: screen-only bash/wrap terminal.
	out, err := ag.waitForLiveReply(context.Background(), "t4kw", "", "prompt", "marker", 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if out.timedOut || out.stillWorking {
		t.Fatalf("bash echo line must not cause a false timeout: %+v", out)
	}
	if !strings.Contains(out.reply, "대기하고 있습니다") {
		t.Fatalf("reply not extracted past bash echo line: %q", out.reply)
	}
	for _, leaked := range []string{"set -e", "dg wrap", "--brief-file"} {
		if strings.Contains(out.reply, leaked) {
			t.Fatalf("extracted reply leaked %q: %q", leaked, out.reply)
		}
	}
}

type countingReadScriptedRunner struct {
	mu        sync.Mutex
	terminal  HcTerminal
	readText  string
	readCalls int
	onSend    func(ctx context.Context, terminal, prompt string) error
	onWait    func(ctx context.Context, terminal string, timeout time.Duration) error
}

func (r *countingReadScriptedRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.terminal, nil
}

func (r *countingReadScriptedRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.readCalls++
	return r.readText, nil
}

func (r *countingReadScriptedRunner) Send(ctx context.Context, terminal, prompt string) error {
	r.mu.Lock()
	fn := r.onSend
	r.mu.Unlock()
	if fn != nil {
		return fn(ctx, terminal, prompt)
	}
	return nil
}

func (r *countingReadScriptedRunner) Wait(ctx context.Context, terminal string, timeout time.Duration) error {
	r.mu.Lock()
	fn := r.onWait
	r.mu.Unlock()
	if fn != nil {
		return fn(ctx, terminal, timeout)
	}
	return nil
}

func (r *countingReadScriptedRunner) reads() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.readCalls
}

func (r *countingReadScriptedRunner) setReadText(s string) {
	r.mu.Lock()
	r.readText = s
	r.mu.Unlock()
}

func appendJSONLEventsFile(t *testing.T, path string, records ...map[string]any) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatalf("mkdir %s: %v", path, err)
	}
	f, err := os.OpenFile(path, os.O_APPEND|os.O_WRONLY|os.O_CREATE, 0o644)
	if err != nil {
		t.Fatalf("open %s: %v", path, err)
	}
	defer f.Close()
	for _, rec := range records {
		b, err := json.Marshal(rec)
		if err != nil {
			t.Fatalf("marshal event: %v", err)
		}
		if _, err := f.Write(append(b, '\n')); err != nil {
			t.Fatalf("write event: %v", err)
		}
	}
}

func TestHerdrWrongFileRepinRaceBgWatchAndCrossTurnMemory(t *testing.T) {
	home := t.TempDir()
	projDir := filepath.Join(home, "work", "shared-repo")
	if err := os.MkdirAll(projDir, 0o755); err != nil {
		t.Fatal(err)
	}

	realTx := filepath.Join(home, ".gemini", "antigravity-cli", "brain", "cid-real-live", ".system_generated", "logs", "transcript.jsonl")
	siblingTx := filepath.Join(home, ".gemini", "antigravity-cli", "brain", "cid-sibling-live", ".system_generated", "logs", "transcript.jsonl")

	// Real transcript has historical local USER_INPUT lines (0..4) before our prompt marker.
	appendJSONLEventsFile(t, realTx,
		map[string]any{"step_index": 1, "type": "SYSTEM_MESSAGE", "content": "Command Working Directory: " + projDir},
		map[string]any{"step_index": 2, "type": "USER_INPUT", "content": "어제 로컬 질문 A"},
		map[string]any{"step_index": 3, "type": "PLANNER_RESPONSE", "content": "어제 로컬 답변 A"},
		map[string]any{"step_index": 4, "type": "USER_INPUT", "content": "어제 로컬 질문 B"},
		map[string]any{"step_index": 5, "type": "PLANNER_RESPONSE", "content": "어제 로컬 답변 B"},
	)
	oldTime := time.Now().Add(-30 * time.Second)
	_ = os.Chtimes(realTx, oldTime, oldTime)

	// Sibling transcript in the same repo is newer, so SnapshotCursor pins siblingTx first.
	appendJSONLEventsFile(t, siblingTx,
		map[string]any{"step_index": 1, "type": "SYSTEM_MESSAGE", "content": "Command Working Directory: " + projDir},
	)

	recHub := newBgRecordingHub(t)
	runner := &countingReadScriptedRunner{
		terminal: HcTerminal{Address: "t4kw", Status: "idle", State: "live", Cwd: projDir, Agent: "antigravity"},
		readText: "❯ ",
	}

	var flushWG sync.WaitGroup
	var readsAtLocalInput int
	runner.onSend = func(_ context.Context, _, prompt string) error {
		// Race: sibling receives local USER_INPUT immediately (before realTx flushes its marker),
		// and terminal screen holds decoy text that must NOT be scraped.
		runner.setReadText("❯ sibling local\nSIBLING SECRET SCREEN")
		appendJSONLEventsFile(t, siblingTx,
			map[string]any{"step_index": 2, "type": "USER_INPUT", "content": "형제 터미널 로컬 입력"},
			map[string]any{"step_index": 3, "type": "PLANNER_RESPONSE", "content": "형제 비공개 답변"},
		)
		readsAtLocalInput = runner.reads()

		// Real transcript flushes marker + final reply AFTER hc wait returns cleanly.
		flushWG.Add(1)
		go func(p string) {
			defer flushWG.Done()
			time.Sleep(35 * time.Millisecond)
			appendJSONLEventsFile(t, realTx,
				map[string]any{"step_index": 6, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + p + "\n</USER_REQUEST>"},
				map[string]any{"step_index": 7, "type": "PLANNER_RESPONSE", "content": "실제 터미널 최종 응답"},
			)
		}(prompt)
		return nil
	}
	runner.onWait = func(_ context.Context, _ string, _ time.Duration) error {
		time.Sleep(5 * time.Millisecond)
		return nil
	}

	ag := &HerdrAgent{
		Hub:                 recHub.client,
		Runner:              runner,
		Terminal:            "t4kw",
		Alias:               "Alpha",
		CLI:                 "antigravity",
		Cwd:                 projDir,
		ConversationID:      "",
		BusyPolicy:          "queue",
		ReplyWait:           2 * time.Second,
		ReplyPollInterval:   8 * time.Millisecond,
		PostWaitSettleGrace: 200 * time.Millisecond,
		Transcripts:         &transcriptsAdapter{inner: &transcripts.Tracker{HomeDir: home}},
		ScreenActivityFn:    func(string) bool { return false },
		LiveStatusFn:        func(string) string { return "" },
	}

	// Turn 1: wrong-file pin -> sibling LocalUserInput at waitDone -> postWaitMode reprobe -> real reply.
	if err := ag.HandleMessages(context.Background(), []hub.Message{
		{ID: 6001, FromID: "ceo", FromRole: "human", RoomID: "r-repin", Text: "1차 질문"},
	}); err != nil {
		t.Fatalf("Turn 1 HandleMessages: %v", err)
	}
	flushWG.Wait()

	sent := recHub.messages()
	if len(sent) != 1 || sent[0].Text != "실제 터미널 최종 응답" {
		t.Fatalf("Turn 1 sent = %+v, want [실제 터미널 최종 응답]", sent)
	}
	if runner.reads() != readsAtLocalInput {
		t.Fatalf("Runner.Read called after unconfirmed local input: got %d, want %d", runner.reads(), readsAtLocalInput)
	}
	if !ag.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to arm cleanly on realTx after reprobe")
	}
	if got := ag.confirmedTranscriptPathFor("antigravity"); got != realTx {
		t.Fatalf("confirmedTranscriptPathFor(antigravity) = %q, want %q", got, realTx)
	}
	if got := ag.confirmedTranscriptPathFor("agy"); got != realTx {
		t.Fatalf("confirmedTranscriptPathFor(agy) = %q, want %q", got, realTx)
	}

	// Verify bgWatch armed on realTx (no false SawLocalUserInput from historical lines 0..4) and relays follow-up.
	appendJSONLEventsFile(t, realTx,
		map[string]any{"step_index": 8, "type": "SYSTEM_MESSAGE", "content": "<SYSTEM_MESSAGE>worker done</SYSTEM_MESSAGE>"},
		map[string]any{"step_index": 9, "type": "PLANNER_RESPONSE", "content": "백그라운드 후속 완료"},
	)
	if !ag.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected bgWatch on realTx to relay background follow-up")
	}
	sent = recHub.messages()
	if len(sent) != 2 || sent[1].Text != "백그라운드 후속 완료" {
		t.Fatalf("bgWatch relay sent = %+v, want 백그라운드 후속 완료", sent)
	}

	// Turn 2: touch siblingTx to be newer than realTx again; agent must remember realTx directly.
	newer := time.Now().Add(5 * time.Second)
	_ = os.Chtimes(siblingTx, newer, newer)
	runner.onSend = func(_ context.Context, _, prompt string) error {
		appendJSONLEventsFile(t, realTx,
			map[string]any{"step_index": 10, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 11, "type": "PLANNER_RESPONSE", "content": "2차 턴 기억된 경로 응답"},
		)
		return nil
	}
	if err := ag.HandleMessages(context.Background(), []hub.Message{
		{ID: 6002, FromID: "ceo", FromRole: "human", RoomID: "r-repin", Text: "2차 질문"},
	}); err != nil {
		t.Fatalf("Turn 2 HandleMessages: %v", err)
	}
	sent = recHub.messages()
	if len(sent) != 3 || sent[2].Text != "2차 턴 기억된 경로 응답" {
		t.Fatalf("Turn 2 sent = %+v, want 2차 턴 기억된 경로 응답", sent)
	}
	if got := ag.confirmedTranscriptPathFor("agy"); got != realTx {
		t.Fatalf("Turn 2 lost confirmedTranscriptPath: got %q, want %q", got, realTx)
	}

	// Turn 3: no TurnStarted ever confirmed (stale/restarted session) -> clears confirmedTranscriptPath.
	runner.setReadText("❯ ")
	runner.onSend = func(_ context.Context, _, _ string) error { return nil }
	ag.PostWaitSettleGrace = 35 * time.Millisecond
	if err := ag.HandleMessages(context.Background(), []hub.Message{
		{ID: 6003, FromID: "ceo", FromRole: "human", RoomID: "r-repin", Text: "3차 미확인 질문"},
	}); err != nil {
		t.Fatalf("Turn 3 HandleMessages: %v", err)
	}
	if got := ag.confirmedTranscriptPathFor("agy"); got != "" {
		t.Fatalf("expected confirmedTranscriptPath to clear after !TurnStarted turn, got %q", got)
	}
}

func TestHerdrUnconfirmedLocalInputNeverScrapesScreenOrArmsBgWatch(t *testing.T) {
	cases := []struct {
		name    string
		waitErr error
	}{
		{name: "clean waitDone enters postWaitMode and settles without scraping", waitErr: nil},
		{name: "waitDone timeout skips scraping and marks localUserInput", waitErr: context.DeadlineExceeded},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			home := t.TempDir()
			projDir := filepath.Join(home, "work", "priv-unconfirmed")
			if err := os.MkdirAll(projDir, 0o755); err != nil {
				t.Fatal(err)
			}
			pinnedTx := filepath.Join(home, ".gemini", "antigravity-cli", "brain", "cid-unconfirmed-only", ".system_generated", "logs", "transcript.jsonl")
			appendJSONLEventsFile(t, pinnedTx,
				map[string]any{"step_index": 1, "type": "SYSTEM_MESSAGE", "content": "Command Working Directory: " + projDir},
			)

			recHub := newBgRecordingHub(t)
			runner := &countingReadScriptedRunner{
				terminal: HcTerminal{Address: "t-priv", Status: "idle", State: "live", Cwd: projDir, Agent: "agy"},
				readText: "❯ ",
			}

			var readsAtLocalInput int
			runner.onSend = func(_ context.Context, _, _ string) error {
				// Terminal screen shows a private local answer, and unconfirmed pinnedTx
				// receives a local USER_INPUT; our peers-bridge marker NEVER flushes.
				runner.setReadText("❯ my private local question\nSECRET LOCAL ANSWER\n")
				appendJSONLEventsFile(t, pinnedTx,
					map[string]any{"step_index": 2, "type": "USER_INPUT", "content": "<USER_REQUEST>\nmy private local question\n</USER_REQUEST>"},
					map[string]any{"step_index": 3, "type": "PLANNER_RESPONSE", "content": "SECRET LOCAL ANSWER"},
				)
				readsAtLocalInput = runner.reads()
				return nil
			}
			runner.onWait = func(_ context.Context, _ string, _ time.Duration) error {
				time.Sleep(5 * time.Millisecond)
				return tc.waitErr
			}

			ag := &HerdrAgent{
				Hub:                 recHub.client,
				Runner:              runner,
				Terminal:            "t-priv",
				Alias:               "PrivBot",
				CLI:                 "agy",
				Cwd:                 projDir,
				ConversationID:      "",
				BusyPolicy:          "queue",
				ReplyWait:           400 * time.Millisecond,
				ReplyPollInterval:   5 * time.Millisecond,
				PostWaitSettleGrace: 40 * time.Millisecond,
				Transcripts:         &transcriptsAdapter{inner: &transcripts.Tracker{HomeDir: home}},
				ScreenActivityFn:    func(string) bool { return false },
				LiveStatusFn:        func(string) string { return "" },
			}

			if err := ag.HandleMessages(context.Background(), []hub.Message{
				{ID: 7001, FromID: "ceo", FromRole: "human", RoomID: "r-priv", Text: "원격 점검"},
			}); err != nil {
				t.Fatalf("HandleMessages: %v", err)
			}

			// (a) SECRET LOCAL ANSWER must NEVER be delivered to the hub.
			for _, msg := range recHub.messages() {
				if strings.Contains(msg.Text, "SECRET LOCAL ANSWER") || strings.Contains(msg.Text, "my private local question") {
					t.Fatalf("leaked private local content to hub: %q", msg.Text)
				}
			}
			// (b) Runner.Read must NEVER be called after local input is observed (zero reads after onSend).
			if got := runner.reads(); got != readsAtLocalInput {
				t.Fatalf("Runner.Read called after local input observed: got %d, want %d", got, readsAtLocalInput)
			}
			// (c) bgWatch must NOT be armed.
			if ag.HasBackgroundWatch() {
				t.Fatal("bgWatch must NOT be armed when unconfirmed transcript saw local input without TurnStarted")
			}
		})
	}
}

func TestHerdrBgWatchRebindsTurnCursorAtMarkerLineOnReprobedTimeout(t *testing.T) {
	home := t.TempDir()
	projDir := filepath.Join(home, "work", "reprobe-timeout-bg")
	if err := os.MkdirAll(projDir, 0o755); err != nil {
		t.Fatal(err)
	}

	realTx := filepath.Join(home, ".gemini", "antigravity-cli", "brain", "cid-real-to", ".system_generated", "logs", "transcript.jsonl")
	siblingTx := filepath.Join(home, ".gemini", "antigravity-cli", "brain", "cid-sib-to", ".system_generated", "logs", "transcript.jsonl")

	// Historical local USER_INPUT lines (0..4) in realTx before our prompt marker at line 5.
	appendJSONLEventsFile(t, realTx,
		map[string]any{"step_index": 1, "type": "SYSTEM_MESSAGE", "content": "Command Working Directory: " + projDir},
		map[string]any{"step_index": 2, "type": "USER_INPUT", "content": "과거 로컬 입력 1"},
		map[string]any{"step_index": 3, "type": "PLANNER_RESPONSE", "content": "과거 로컬 답변 1"},
		map[string]any{"step_index": 4, "type": "USER_INPUT", "content": "과거 로컬 입력 2"},
		map[string]any{"step_index": 5, "type": "PLANNER_RESPONSE", "content": "과거 로컬 답변 2"},
	)
	oldTime := time.Now().Add(-20 * time.Second)
	_ = os.Chtimes(realTx, oldTime, oldTime)

	// Sibling is newer with 1 line so turnCursor initially pins siblingTx (LineCount=1).
	appendJSONLEventsFile(t, siblingTx,
		map[string]any{"step_index": 1, "type": "SYSTEM_MESSAGE", "content": "Command Working Directory: " + projDir},
	)

	recHub := newBgRecordingHub(t)
	runner := &bgScriptedRunner{
		terminal: HcTerminal{Address: "t-to", Status: "working", State: "live", Cwd: projDir, Agent: "agy"},
	}
	runner.onSend = func(_ context.Context, _, prompt string) error {
		// Real transcript starts working on our prompt (marker at line 5) but doesn't finish before ReplyWait.
		appendJSONLEventsFile(t, realTx,
			map[string]any{"step_index": 6, "type": "USER_INPUT", "content": "<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>"},
			map[string]any{"step_index": 7, "type": "PLANNER_RESPONSE", "tool_calls": []any{map[string]any{"name": "run_command"}}},
		)
		return nil
	}
	runner.onWait = func(ctx context.Context, _ string, _ time.Duration) error {
		<-ctx.Done()
		return ctx.Err()
	}

	ag := &HerdrAgent{
		Hub:               recHub.client,
		Runner:            runner,
		Terminal:          "t-to",
		Alias:             "TimeoutBot",
		CLI:               "agy",
		Cwd:               projDir,
		ConversationID:    "",
		BusyPolicy:        "queue",
		ReplyWait:         80 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		Transcripts:       &transcriptsAdapter{inner: &transcripts.Tracker{HomeDir: home}},
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
	}

	if err := ag.HandleMessages(context.Background(), []hub.Message{
		{ID: 7101, FromID: "ceo", FromRole: "human", RoomID: "r-to", Text: "오래 걸리는 작업"},
	}); err != nil {
		t.Fatalf("HandleMessages: %v", err)
	}
	if !ag.HasBackgroundWatch() {
		t.Fatal("expected bgWatch to arm after timedOutStillWorking on reprobed realTx")
	}

	// Now realTx finishes the turn; bgWatch MUST relay without false SawLocalUserInput from lines 0..4!
	appendJSONLEventsFile(t, realTx,
		map[string]any{"step_index": 8, "type": "TOOL_RESULT", "content": "ok"},
		map[string]any{"step_index": 9, "type": "PLANNER_RESPONSE", "content": "타임아웃 후 실제 파일 최종 완료"},
	)
	if !ag.PollBackgroundFollowup(context.Background()) {
		t.Fatal("expected bgWatch rebound at MarkerLineIdx to relay final reply without false local disarm")
	}
	sent := recHub.messages()
	if len(sent) < 2 || sent[len(sent)-1].Text != "타임아웃 후 실제 파일 최종 완료" {
		t.Fatalf("unexpected hub messages: %+v", sent)
	}
}

const testClaudeNBSP = "\u00a0"

func testClaudeBoxScreen(body string) string {
	return body +
		"────────────────────────────────────────────────────────────────\n" +
		"❯" + testClaudeNBSP + "/\n" +
		"────────────────────────────────────────────────────────────────\n" +
		"  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt · ← 6 agents\n"
}

type stagedScreenRunner struct {
	mu           sync.Mutex
	terminal     HcTerminal
	activeReads  int
	activeScreen string
	finalScreen  string
	readCalls    int
	waitDelay    time.Duration
	waitErr      error
}

func (r *stagedScreenRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.terminal, nil
}

func (r *stagedScreenRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.readCalls++
	if r.activeReads > 0 {
		r.activeReads--
		return r.activeScreen, nil
	}
	return r.finalScreen, nil
}

func (r *stagedScreenRunner) Send(context.Context, string, string) error { return nil }

func (r *stagedScreenRunner) Wait(ctx context.Context, _ string, _ time.Duration) error {
	if r.waitDelay <= 0 {
		return r.waitErr
	}
	timer := time.NewTimer(r.waitDelay)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return r.waitErr
	}
}

func (r *stagedScreenRunner) reads() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.readCalls
}

type beforeAfterReadRunner struct {
	mu         sync.Mutex
	terminal   HcTerminal
	beforeText string
	afterText  string
	reads      int
}

func (r *beforeAfterReadRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.terminal, nil
}

func (r *beforeAfterReadRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.reads++
	if r.reads == 1 {
		return r.beforeText, nil
	}
	return r.afterText, nil
}

func (r *beforeAfterReadRunner) Send(context.Context, string, string) error { return nil }

type liveListRunner struct {
	terminals []HcTerminal
}

func (r *liveListRunner) List(context.Context) ([]HcTerminal, error) { return r.terminals, nil }

func (r *liveListRunner) Find(_ context.Context, terminal string) (HcTerminal, error) {
	for _, t := range r.terminals {
		if strings.EqualFold(strings.TrimSpace(t.Address), strings.TrimSpace(terminal)) {
			return t, nil
		}
	}
	return HcTerminal{}, fmt.Errorf("terminal %q not found", terminal)
}

func (r *liveListRunner) Read(context.Context, string, int) (string, error) { return "", nil }

func (r *liveListRunner) Send(context.Context, string, string) error { return nil }

type lockCheckingActivitySender struct {
	agent *HerdrAgent

	mu               sync.Mutex
	idleCalls        int
	lockedDuringIdle bool
}

func (s *lockCheckingActivitySender) SetActivityAs(_ context.Context, _, state, _ string) (map[string]any, error) {
	if state == activityStateIdle {
		locked := s.agent != nil && s.agent.mu.TryLock()
		if locked {
			s.agent.mu.Unlock()
		}
		s.mu.Lock()
		s.idleCalls++
		if s.agent != nil && !locked {
			s.lockedDuringIdle = true
		}
		s.mu.Unlock()
	}
	return map[string]any{"ok": true}, nil
}

func (s *lockCheckingActivitySender) snapshot() (idleCalls int, lockedDuringIdle bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.idleCalls, s.lockedDuringIdle
}

type dummyAgyRunner struct{}

func (dummyAgyRunner) RunResume(context.Context, string, string, string) (string, error) {
	return "", nil
}

func TestWaitForLiveReplyClaudeSpinnerWaitsAndTimeoutReturnsStillWorking(t *testing.T) {
	busyScreen := testClaudeBoxScreen("> [peers-bridge · CEO] 테스트 실행해줘\n" +
		"먼저 코드를 확인하겠습니다.\n" +
		"✳ Running tests… (4s)\n" +
		"  ⎿  Tip: Use /status to inspect the current session.\n" +
		"    deeper-indented continuation line\n" +
		"  … +3 pending\n")
	runner := &staticReadRunner{
		terminal: HcTerminal{Address: "t155", Status: "running", State: "live", Agent: "claude"},
		readText: busyScreen,
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t155",
		CLI:               "claude",
		ReplyWait:         40 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  transcripts.ScreenHasForegroundActivity,
		LiveStatusFn:      transcripts.ExtractHcLiveStatus,
	}
	out, err := ag.waitForLiveReply(context.Background(), "t155", "", "prompt", "[peers-bridge · CEO]", 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if strings.TrimSpace(out.reply) != "" {
		t.Fatalf("intermediate prose must not be emitted while spinner is active: %q", out.reply)
	}
	if !out.stillWorking || !out.timedOut {
		t.Fatalf("expected timed-out still-working outcome, got %+v", out)
	}
}

func TestWaitForLiveReplyCompletedClaudeTurnEmitsFinalReplyImmediately(t *testing.T) {
	doneScreen := testClaudeBoxScreen("> [peers-bridge · CEO] 테스트 실행해줘\n" +
		"완료했습니다.\n" +
		"✻ Baked for 14s\n" +
		"  ⎿  Tip: Use /status to inspect the current session.\n")
	runner := &staticReadRunner{
		terminal: HcTerminal{Address: "t155", Status: "idle", State: "live", Agent: "claude"},
		readText: doneScreen,
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t155",
		CLI:               "claude",
		ReplyWait:         500 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  transcripts.ScreenHasForegroundActivity,
		LiveStatusFn:      transcripts.ExtractHcLiveStatus,
	}
	start := time.Now()
	out, err := ag.waitForLiveReply(context.Background(), "t155", "", "prompt", "[peers-bridge · CEO]", 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if out.timedOut || out.stillWorking {
		t.Fatalf("completed turn must not time out: %+v", out)
	}
	if out.reply != "완료했습니다." {
		t.Fatalf("reply = %q, want 완료했습니다.", out.reply)
	}
	if elapsed := time.Since(start); elapsed > 300*time.Millisecond {
		t.Fatalf("completed turn was not emitted promptly: %s", elapsed)
	}
}

func TestWaitForLiveReplyEarlyWaitWhileSpinnerActiveSettlesFinalAnswer(t *testing.T) {
	activeScreen := testClaudeBoxScreen("> [peers-bridge · CEO] 테스트 실행해줘\n" +
		"먼저 코드를 확인하겠습니다.\n" +
		"✽ Working… (1s)\n" +
		"  ⎿  Tip: still running\n")
	finalScreen := testClaudeBoxScreen("> [peers-bridge · CEO] 테스트 실행해줘\n" +
		"최종 답변입니다.\n" +
		"✻ Baked for 14s\n" +
		"  ⎿  Tip: done\n")
	runner := &stagedScreenRunner{
		terminal:     HcTerminal{Address: "t155", Status: "running", State: "live", Agent: "claude"},
		activeReads:  1,
		activeScreen: activeScreen,
		finalScreen:  finalScreen,
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t155",
		CLI:               "claude",
		ReplyWait:         500 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  transcripts.ScreenHasForegroundActivity,
		LiveStatusFn:      transcripts.ExtractHcLiveStatus,
	}
	out, err := ag.waitForLiveReply(context.Background(), "t155", "", "prompt", "[peers-bridge · CEO]", 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if out.reply != "최종 답변입니다." {
		t.Fatalf("reply = %q, want 최종 답변입니다.", out.reply)
	}
	if out.timedOut {
		t.Fatalf("settled answer must not be reported as timeout: %+v", out)
	}
	if runner.reads() < 3 {
		t.Fatalf("expected post-wait settle reads, got %d", runner.reads())
	}
}

func TestWaitForLiveReplyWaitTimeoutWhileSpinnerActiveDoesNotEmitPartialProse(t *testing.T) {
	activeScreen := testClaudeBoxScreen("> [peers-bridge · CEO] 테스트 실행해줘\n" +
		"먼저 코드를 확인하겠습니다.\n" +
		"✳ Running tests… (4s)\n" +
		"  ⎿  Tip: still running\n")
	runner := &stagedScreenRunner{
		terminal:     HcTerminal{Address: "t155", Status: "running", State: "live", Agent: "claude"},
		activeReads:  100,
		activeScreen: activeScreen,
		finalScreen:  activeScreen,
		waitErr:      context.DeadlineExceeded,
	}
	ag := &HerdrAgent{
		Runner:            runner,
		Terminal:          "t155",
		CLI:               "claude",
		ReplyWait:         500 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  transcripts.ScreenHasForegroundActivity,
		LiveStatusFn:      transcripts.ExtractHcLiveStatus,
	}
	out, err := ag.waitForLiveReply(context.Background(), "t155", "", "prompt", "[peers-bridge · CEO]", 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if strings.TrimSpace(out.reply) != "" {
		t.Fatalf("wait timeout with active spinner emitted partial prose: %q", out.reply)
	}
	if !out.timedOut || !out.stillWorking {
		t.Fatalf("expected timed-out still-working outcome, got %+v", out)
	}
}

func TestHerdrResolveAgentCLIExactMapAndDiscovery(t *testing.T) {
	cases := map[string]string{
		"claude":                     "claude",
		"/usr/local/bin/claude-code": "claude",
		"claude.exe":                 "claude",
		"Claude-CLI.BAT":             "claude",
		"codex":                      "codex",
		"openai-codex":               "codex",
		`C:\tools\codex.cmd`:         "codex",
		"gemini-cli":                 "gemini",
		"antigravity":                "agy",
		"antigravity-cli":            "agy",
		"pi-coding-agent":            "pi",
		"devin":                      "devin",
		"devin-cli":                  "devin",
		"grok-cli":                   "grok",
		"opencode":                   "opencode",
		"claude-sonnet":              "",
		"ping":                       "",
		"pip":                        "",
		"pico":                       "",
		"zsh":                        "",
		"bash":                       "",
		"fish":                       "",
		"pwsh":                       "",
		"powershell":                 "",
		"cmd.exe":                    "",
		"":                           "",
	}
	for raw, want := range cases {
		if got := HerdrResolveAgentCLI(raw); got != want {
			t.Fatalf("HerdrResolveAgentCLI(%q) = %q, want %q", raw, got, want)
		}
	}

	live := func(agent string) HcTerminal {
		return HcTerminal{Address: "t1", State: "live", Agent: agent}
	}
	for _, agent := range []string{"claude", "claude-code", "claude.exe", "antigravity", "devin", "codex"} {
		if !IsDiscoverableHerdrTerminal(live(agent)) {
			t.Fatalf("expected %q to be discoverable", agent)
		}
	}
	for _, agent := range []string{"zsh", "ping", "pico", "grok", "claude-sonnet", ""} {
		if IsDiscoverableHerdrTerminal(live(agent)) {
			t.Fatalf("expected %q NOT to be discoverable", agent)
		}
	}
	if IsDiscoverableHerdrTerminal(HcTerminal{Address: "t1", State: "closed", Agent: "claude"}) {
		t.Fatal("closed terminal must not be discoverable")
	}
	if IsDiscoverableHerdrTerminal(HcTerminal{Address: "t1", State: "live", Agent: "claude", Parent: "t0"}) {
		t.Fatal("child terminal must not be discoverable")
	}
	for _, key := range []string{"antigravity", "agy", "claude", "codex", "pi", "gemini", "devin", "opencode"} {
		if _, ok := herdrDiscoverableAIAgents[key]; !ok {
			t.Fatalf("allowlist lost %q", key)
		}
	}
	if len(herdrDiscoverableAIAgents) != 8 {
		t.Fatalf("discoverable allowlist size = %d, want 8", len(herdrDiscoverableAIAgents))
	}
}

func TestHerdrLiveCLISyncDoesNotResetMatchingAndDispatchSwitchClearsState(t *testing.T) {
	ctx := context.Background()

	// 1) Matching sync must not reset CLI/ConversationID/watch.
	recHub := newBgRecordingHub(t)
	matchAgent := &HerdrAgent{
		Hub:            recHub.client,
		Terminal:       "t155",
		Alias:          "ClaudeBot",
		CLI:            "agy",
		ConversationID: "cid-agy",
		Cwd:            "/proj",
	}
	matchAgent.mu.Lock()
	matchAgent.bgWatch = &herdrBgWatch{
		fromID: "ceo", fromKind: "human", roomID: "room-1",
		cursor: "c1", cursorPath: "/tmp/old-watch.jsonl",
		expiresAt: time.Now().Add(time.Hour), relaysLeft: 1,
	}
	matchAgent.mu.Unlock()
	children := []*herdrManagedChild{{
		sess:   HerdrHostSessionConfig{Alias: "ClaudeBot", Terminal: "t155"},
		agent:  matchAgent,
		client: recHub.client,
	}}
	runner := &liveListRunner{terminals: []HcTerminal{{Address: "t155", State: "live", Agent: "agy"}}}
	if _, ok := syncHerdrSessionStatuses(ctx, runner, nil, children); !ok {
		t.Fatal("syncHerdrSessionStatuses returned no list")
	}
	if matchAgent.liveCLI != "" || matchAgent.effectiveCLI() != "agy" {
		t.Fatalf("matching sync reset CLI: liveCLI=%q effective=%q", matchAgent.liveCLI, matchAgent.effectiveCLI())
	}
	if matchAgent.effectiveConversationID() != "cid-agy" {
		t.Fatalf("matching sync dropped ConversationID: %q", matchAgent.effectiveConversationID())
	}
	if !matchAgent.HasBackgroundWatch() {
		t.Fatal("matching sync must not clear armed bgWatch")
	}

	// 1b) Real sync switch agy -> claude reconciles live CLI, clears the old
	// conversation/watch, and releases bg activity outside a.mu.
	matchSender := &lockCheckingActivitySender{agent: matchAgent}
	matchAgent.Activity = NewActivityStreamer(ActivityStreamerConfig{Sender: matchSender})
	matchPeer := matchAgent.activityPeerID()
	matchAgent.Activity.HoldBackground(ctx, matchPeer, "old phase", time.Now().Add(time.Minute))
	runner.terminals = []HcTerminal{{Address: "t155", State: "live", Agent: "claude"}}
	if _, ok := syncHerdrSessionStatuses(ctx, runner, nil, children); !ok {
		t.Fatal("syncHerdrSessionStatuses returned no list on switch")
	}
	if matchAgent.effectiveCLI() != "claude" {
		t.Fatalf("sync switch effectiveCLI = %q, want claude", matchAgent.effectiveCLI())
	}
	if matchAgent.effectiveConversationID() != "" {
		t.Fatalf("sync switch kept old ConversationID: %q", matchAgent.effectiveConversationID())
	}
	if matchAgent.HasBackgroundWatch() {
		t.Fatal("sync switch must clear old bgWatch")
	}
	matchAgent.Activity.mu.Lock()
	matchBGHeld := matchAgent.Activity.peers[matchPeer] != nil && matchAgent.Activity.peers[matchPeer].bgHeld
	matchAgent.Activity.mu.Unlock()
	if matchBGHeld {
		t.Fatal("sync switch did not release bg activity hold")
	}
	if calls, locked := matchSender.snapshot(); calls == 0 || locked {
		t.Fatalf("sync switch release invalid: idleCalls=%d lockedDuringIdle=%v", calls, locked)
	}

	// 2) Real switch inside dispatchLiveHC: clears watch before capture, uses
	// cliHint=claude + empty cid, releases activity outside a.mu, disables agy fallback.
	recHub2 := newBgRecordingHub(t)
	readRunner := &beforeAfterReadRunner{
		terminal:   HcTerminal{Address: "t155", Status: "idle", State: "live", Agent: "claude", Cwd: "/proj"},
		beforeText: "시작\n",
		afterText:  "시작\n클로드 최종 답변입니다.",
	}
	tracker := &waitFlushTracker{}
	agent := &HerdrAgent{
		Hub:               recHub2.client,
		Runner:            readRunner,
		Terminal:          "t155",
		Alias:             "ClaudeBot",
		CLI:               "agy",
		ConversationID:    "cid-agy",
		Cwd:               "/proj",
		ReplyWait:         300 * time.Millisecond,
		ReplyPollInterval: 5 * time.Millisecond,
		Transcripts:       tracker,
		ReplyRefiner:      transcripts.ExtractRefinedHcReply,
		ScreenActivityFn:  func(string) bool { return false },
		LiveStatusFn:      func(string) string { return "" },
		AgyRunner:         dummyAgyRunner{},
	}
	sender := &lockCheckingActivitySender{agent: agent}
	agent.Activity = NewActivityStreamer(ActivityStreamerConfig{Sender: sender})
	peerID := agent.activityPeerID()
	agent.Activity.HoldBackground(ctx, peerID, "old background work", time.Now().Add(time.Minute))
	agent.mu.Lock()
	agent.bgWatch = &herdrBgWatch{
		fromID: "ceo", fromKind: "human", roomID: "room-1",
		cursor: "c1", cursorPath: "/tmp/old-watch.jsonl",
		expiresAt: time.Now().Add(time.Hour), relaysLeft: 1,
	}
	agent.mu.Unlock()

	botMsg := hub.Message{ID: 9, FromID: "bot1", FromKind: "agent", FromRole: "agent", RoomID: "room-1", Text: "리뷰"}
	term := HcTerminal{Address: "t155", Status: "idle", State: "live", Agent: "claude", Cwd: "/proj"}
	if err := agent.dispatchLiveHC(ctx, botMsg, term, "prompt", "[peers-bridge · bot1]", false); err != nil {
		t.Fatal(err)
	}
	if agent.liveCLI != "claude" || agent.effectiveCLI() != "claude" {
		t.Fatalf("live CLI not reconciled: liveCLI=%q effective=%q", agent.liveCLI, agent.effectiveCLI())
	}
	if agent.effectiveConversationID() != "" {
		t.Fatalf("switched CLI must not reuse old ConversationID: %q", agent.effectiveConversationID())
	}
	if agent.canUseAgyFallback() {
		t.Fatal("switched claude CLI must disable agy fallback")
	}
	if agent.HasBackgroundWatch() {
		t.Fatal("old agy bgWatch must not be restored after CLI switch")
	}
	tracker.mu.Lock()
	snapshots := append([]herdrSnapshotCall(nil), tracker.snapshots...)
	tracker.mu.Unlock()
	if len(snapshots) != 1 {
		t.Fatalf("transcript SnapshotCursor calls = %d, want 1", len(snapshots))
	}
	if snapshots[0].cli != "claude" || snapshots[0].cid != "" {
		t.Fatalf("snapshot args = %+v, want cli=claude cid=\"\"", snapshots[0])
	}
	agent.Activity.mu.Lock()
	bgHeld := agent.Activity.peers[peerID] != nil && agent.Activity.peers[peerID].bgHeld
	agent.Activity.mu.Unlock()
	if bgHeld {
		t.Fatal("releaseBgWatchActivity was not called; bg activity hold still pinned")
	}
	idleCalls, locked := sender.snapshot()
	if idleCalls == 0 {
		t.Fatal("expected activity idle release after CLI switch")
	}
	if locked {
		t.Fatal("releaseBgWatchActivity must be called outside a.mu (activity emit observed lock held)")
	}
	sent := recHub2.messages()
	foundReply := false
	for _, m := range sent {
		if strings.Contains(m.Text, "클로드 최종 답변입니다.") {
			foundReply = true
		}
	}
	if !foundReply {
		t.Fatalf("expected final screen reply sent, got %+v", sent)
	}
}

func TestHerdrUnsupportedLiveCLISkipsTranscriptDiscovery(t *testing.T) {
	for _, cli := range []string{"devin", "grok"} {
		t.Run(cli, func(t *testing.T) {
			recHub := newBgRecordingHub(t)
			tracker := &waitFlushTracker{}
			runner := &beforeAfterReadRunner{
				terminal:   HcTerminal{Address: "t-unsupported", Status: "idle", State: "live", Agent: cli},
				beforeText: "이전 화면\n",
				afterText:  "이전 화면\n화면 캡처 최종 답변입니다.",
			}
			ag := &HerdrAgent{
				Hub:               recHub.client,
				Runner:            runner,
				Terminal:          "t-unsupported",
				Alias:             "UnsupportedBot",
				CLI:               cli,
				ConversationID:    "other-session-cid",
				Cwd:               "/proj",
				ReplyWait:         200 * time.Millisecond,
				ReplyPollInterval: 5 * time.Millisecond,
				Transcripts:       tracker,
				ReplyRefiner:      transcripts.ExtractRefinedHcReply,
				ScreenActivityFn:  func(string) bool { return false },
				LiveStatusFn:      func(string) string { return "" },
			}
			msg := hub.Message{ID: 1, FromID: "ceo", FromRole: "human", RoomID: "room-1", Text: "안녕"}
			term := HcTerminal{Address: "t-unsupported", Status: "idle", State: "live", Agent: cli}
			if err := ag.dispatchLiveHC(context.Background(), msg, term, "prompt", "[peers-bridge · CEO]", false); err != nil {
				t.Fatal(err)
			}
			tracker.mu.Lock()
			snapshots := len(tracker.snapshots)
			polls := tracker.polls
			tracker.mu.Unlock()
			if snapshots != 0 || polls != 0 {
				t.Fatalf("unsupported CLI %q touched transcripts: snapshots=%d polls=%d", cli, snapshots, polls)
			}
			sent := recHub.messages()
			found := false
			for _, m := range sent {
				if strings.Contains(m.Text, "other-session-cid") {
					t.Fatalf("cross-session bleed detected: %+v", sent)
				}
				if strings.Contains(m.Text, "화면 캡처 최종 답변입니다.") {
					found = true
				}
			}
			if !found {
				t.Fatalf("expected screen-capture reply for %q, got %+v", cli, sent)
			}
		})
	}
}
