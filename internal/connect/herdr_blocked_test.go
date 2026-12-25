package connect

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

const hcBlockedJSON = `{"error":{"hint":"typing would answer its dialog; read its screen first (hc read t4kw), or --force","kind":"blocked","message":"t4kw is blocked (permission)"}}`

type sentNote struct {
	To, Text, Room string
	ReplyTo        int64
}

// blockedTestHub keeps an inbox with the broker's delivery rules: polls return
// undelivered rows, and a message that quotes a row marks that row delivered.
type blockedTestHub struct {
	mu        sync.Mutex
	inbox     []hub.Message
	delivered map[int64]bool
	sent      []sentNote
	activity  []string
}

func (h *blockedTestHub) add(id int64, from, room, text string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	kind, role := "peer", "human"
	if strings.HasPrefix(room, "peer:") || from == "hubbot" {
		role = "peer"
	}
	h.inbox = append(h.inbox, hub.Message{ID: id, FromID: from, FromAlias: from, FromKind: kind, FromRole: role, ToID: "p-test", RoomID: room, Text: text})
}

func (h *blockedTestHub) isDelivered(id int64) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.delivered[id]
}

func (h *blockedTestHub) notes() []sentNote {
	h.mu.Lock()
	defer h.mu.Unlock()
	return append([]sentNote(nil), h.sent...)
}

func (h *blockedTestHub) activities() string {
	h.mu.Lock()
	defer h.mu.Unlock()
	return strings.Join(h.activity, "\n")
}

func (h *blockedTestHub) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/json")
	var body map[string]any
	_ = json.NewDecoder(r.Body).Decode(&body)
	h.mu.Lock()
	defer h.mu.Unlock()
	switch r.URL.Path {
	case "/register":
		fmt.Fprint(w, `{"id":"p-test"}`)
	case "/poll-messages":
		out := []hub.Message{}
		for _, m := range h.inbox {
			if !h.delivered[m.ID] {
				out = append(out, m)
			}
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"messages": out})
	case "/mark-message-delivered":
		id, _ := body["id"].(float64)
		h.delivered[int64(id)] = true
		fmt.Fprint(w, `{"ok":true}`)
	case "/activity":
		h.activity = append(h.activity, fmt.Sprintf("%v %v", body["activity"], body["activity_detail"]))
		fmt.Fprint(w, `{"ok":true}`)
	case "/send-message":
		reply, _ := body["reply_to_id"].(float64)
		if reply > 0 {
			h.delivered[int64(reply)] = true
		}
		n := sentNote{ReplyTo: int64(reply)}
		n.To, _ = body["to_id"].(string)
		n.Text, _ = body["text"].(string)
		n.Room, _ = body["room_id"].(string)
		h.sent = append(h.sent, n)
		fmt.Fprint(w, `{"ok":true,"id":9000}`)
	default:
		fmt.Fprint(w, `{"ok":true}`)
	}
}

// blockedRunner is a terminal whose dialog a test opens and closes. Send refuses
// like `hc send` does, and answers each accepted prompt on the screen.
type blockedRunner struct {
	mu         sync.Mutex
	blocked    bool
	hideStatus bool // `hc ls` lags behind: only `hc send` knows about the dialog
	openOnSend int  // open the dialog right before the n-th send attempt
	attempts   int
	typed      []string
	status     HcTerminalStatus
}

func (r *blockedRunner) set(blocked bool) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.blocked = blocked
}

func (r *blockedRunner) prompts() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]string(nil), r.typed...)
}

func (r *blockedRunner) sendAttempts() int {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.attempts
}

func (r *blockedRunner) Find(context.Context, string) (HcTerminal, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	status := "idle"
	if r.blocked && !r.hideStatus {
		status = "blocked"
	}
	return HcTerminal{Address: "t4kw", State: "live", Status: status, Agent: "devin"}, nil
}

func (r *blockedRunner) Read(context.Context, string, int) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	screen := "ready"
	for i, p := range r.typed {
		screen += "\n" + p + fmt.Sprintf("\nanswer %d", i+1)
	}
	if r.blocked {
		screen += "\nAllow this command? 1. Yes 2. No"
	}
	return screen, nil
}

func (r *blockedRunner) Send(_ context.Context, _, prompt string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.attempts++
	if r.openOnSend > 0 && r.attempts == r.openOnSend {
		r.blocked = true
	}
	if r.blocked {
		return errors.New(hcBlockedJSON)
	}
	r.typed = append(r.typed, prompt)
	return nil
}

func (r *blockedRunner) Inspect(context.Context, string) (HcTerminalStatus, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.status, nil
}

type blockedHarness struct {
	hub    *blockedTestHub
	runner *blockedRunner
	client *hub.Client
	agent  *HerdrAgent
	stop   func()
}

func newBlockedHarness(t *testing.T, async bool) *blockedHarness {
	t.Helper()
	th := &blockedTestHub{delivered: map[int64]bool{}}
	ts := httptest.NewServer(th)
	t.Cleanup(ts.Close)
	hc := hub.New(config.Config{BrokerURL: ts.URL, Name: "lead", StateDir: t.TempDir()})
	if err := hc.SavePeerID("p-test"); err != nil {
		t.Fatal(err)
	}
	h := &blockedHarness{hub: th, client: hc, runner: &blockedRunner{
		blocked: true,
		status:  HcTerminalStatus{State: "blocked", Kind: "permission", Msg: "Claude needs your permission"},
	}}
	h.start(t, async)
	return h
}

// start runs a bridge like the real one: daemon + core middleware + agent.
func (h *blockedHarness) start(t *testing.T, async bool) {
	t.Helper()
	h.agent = &HerdrAgent{
		Hub: h.client, Runner: h.runner, Terminal: "t4kw", Alias: "리드", CLI: "devin", BusyPolicy: "queue",
		ReplyWait: 300 * time.Millisecond, ReplyPollInterval: 5 * time.Millisecond,
		BlockedProbeInterval: 10 * time.Millisecond, BlockedNoticeDelay: -1, DisableBgWatch: true,
	}
	handler := WrapHandlerWithCommonCore(h.agent, CoreMiddlewareConfig{
		Hub:   h.client,
		Async: AsyncReceptionConfig{Enabled: async, SilentAck: true},
	})
	if mw := handler.(*CoreMiddleware); mw.async != nil {
		mw.async.deferRetry = 10 * time.Millisecond
	}
	d := NewDaemon(h.client, handler)
	d.PollInterval = 15 * time.Millisecond
	d.SkipUnregisterOnExit = true
	d.Logger = func(string) {}
	d.streamEventsFn = func(ctx context.Context, _ string, _ func(hub.Event)) error { <-ctx.Done(); return ctx.Err() }
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() { defer close(done); _ = d.Run(ctx) }()
	var once sync.Once
	h.stop = func() { once.Do(func() { cancel(); <-done }) }
	t.Cleanup(h.stop)
}

func waitHeld(t *testing.T, what string, cond func() bool) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for !cond() {
		if time.Now().After(deadline) {
			t.Fatalf("timed out waiting for %s", what)
		}
		time.Sleep(3 * time.Millisecond)
	}
}

func promptOrder(prompts []string, words ...string) []string {
	var got []string
	joined := strings.Join(prompts, "\n")
	for joined != "" {
		best, at := "", -1
		for _, w := range words {
			if i := strings.Index(joined, w); i >= 0 && (at < 0 || i < at) {
				best, at = w, i
			}
		}
		if at < 0 {
			break
		}
		got = append(got, best)
		joined = joined[at+len(best):]
	}
	return got
}

func forBothReceptionModes(t *testing.T, fn func(t *testing.T, async bool)) {
	for _, async := range []bool{false, true} {
		t.Run(fmt.Sprintf("async=%v", async), func(t *testing.T) { fn(t, async) })
	}
}

func TestHerdrBlockedHoldsThenDeliversInOrderOnce(t *testing.T) {
	forBothReceptionModes(t, func(t *testing.T, async bool) {
		h := newBlockedHarness(t, async)
		h.hub.add(1, "duet", "peer:duet:p-test", "first-msg")
		h.hub.add(2, "ceo", "direct:p-test", "second-msg")
		h.hub.add(3, "duet", "peer:duet:p-test", "third-msg")

		waitHeld(t, "held notices", func() bool { return len(h.hub.notes()) >= 2 })
		time.Sleep(80 * time.Millisecond)

		if n := h.runner.sendAttempts(); n != 0 {
			t.Fatalf("tried to type into a blocked terminal %d times", n)
		}
		notes := h.hub.notes()
		if len(notes) != 2 {
			t.Fatalf("want one notice per sender and room, got %+v", notes)
		}
		for _, n := range notes {
			if strings.Contains(n.Text, "{") || strings.Contains(n.Text, "--force") || !strings.Contains(n.Text, "권한 확인 창이 떠 있어 메시지를 보관했습니다") {
				t.Fatalf("unexpected notice: %q", n.Text)
			}
			if n.ReplyTo != 0 {
				t.Fatalf("notice quotes %d, which makes the hub drop the held message", n.ReplyTo)
			}
			if gotDialog := strings.Contains(n.Text, "Claude needs your permission"); gotDialog != (n.To == "ceo") {
				t.Fatalf("dialog text belongs only in the person's 1:1 room: %+v", n)
			}
		}
		for id := int64(1); id <= 3; id++ {
			if h.hub.isDelivered(id) {
				t.Fatalf("message %d left the hub inbox while held", id)
			}
		}
		if got := h.hub.activities(); !strings.Contains(got, "권한 확인 창 응답 대기 중") {
			t.Fatalf("blocked status is not visible on the hub: %q", got)
		}

		h.runner.set(false)
		waitHeld(t, "delivery", func() bool {
			return h.hub.isDelivered(1) && h.hub.isDelivered(2) && h.hub.isDelivered(3)
		})
		time.Sleep(80 * time.Millisecond)
		words := []string{"first-msg", "second-msg", "third-msg"}
		if got := promptOrder(h.runner.prompts(), words...); !reflect.DeepEqual(got, words) {
			t.Fatalf("typed %v, want %v once each", got, words)
		}
		if h.agent.heldCount() != 0 {
			t.Fatalf("%d messages still held after delivery", h.agent.heldCount())
		}
	})
}

func TestHerdrBlockedMessagesSurviveBridgeRestart(t *testing.T) {
	forBothReceptionModes(t, func(t *testing.T, async bool) {
		h := newBlockedHarness(t, async)
		h.hub.add(1, "ceo", "direct:p-test", "keep-me")
		waitHeld(t, "hold", func() bool { return len(h.hub.notes()) == 1 })
		h.stop()
		h.runner.set(false)
		h.start(t, async)
		waitHeld(t, "delivery after restart", func() bool { return len(h.runner.prompts()) == 1 })
		if !strings.Contains(h.runner.prompts()[0], "keep-me") {
			t.Fatalf("typed %q", h.runner.prompts()[0])
		}
	})
}

// The dialog opens after the status check, so only `hc send` reports it.
func TestHerdrBlockedAtSendIsRetriedNotBounced(t *testing.T) {
	forBothReceptionModes(t, func(t *testing.T, async bool) {
		h := newBlockedHarness(t, async)
		h.runner.mu.Lock()
		h.runner.blocked, h.runner.hideStatus, h.runner.openOnSend = false, true, 1
		h.runner.mu.Unlock()
		h.hub.add(1, "ceo", "direct:p-test", "late-msg")
		waitHeld(t, "refused send", func() bool { return h.runner.sendAttempts() >= 1 })
		waitHeld(t, "hold", func() bool { return h.agent.heldCount() == 1 })
		h.runner.set(false)
		waitHeld(t, "delivery", func() bool { return len(h.runner.prompts()) == 1 && h.hub.isDelivered(1) })
		time.Sleep(60 * time.Millisecond)
		if got := len(h.runner.prompts()); got != 1 {
			t.Fatalf("typed %d times", got)
		}
		for _, n := range h.hub.notes() {
			if strings.Contains(n.Text, "전송 실패") {
				t.Fatalf("bounced a held message: %q", n.Text)
			}
		}
	})
}

func TestHerdrFollowupBatchWaitsForDialog(t *testing.T) {
	th := &blockedTestHub{delivered: map[int64]bool{}}
	ts := httptest.NewServer(th)
	defer ts.Close()
	hc := hub.New(config.Config{BrokerURL: ts.URL, Name: "lead", StateDir: t.TempDir()})
	_ = hc.SavePeerID("p-test")
	r := &blockedRunner{blocked: true}
	ag := &HerdrAgent{Hub: hc, Runner: r, Terminal: "t4kw", Alias: "리드", BlockedProbeInterval: 5 * time.Millisecond, BlockedNoticeDelay: -1}
	m := hub.Message{ID: 7, FromID: "ceo", FromRole: "human", RoomID: "direct:p-test", Text: "follow-up"}

	done := make(chan error, 1)
	go func() { done <- ag.enqueueLiveFollowup(context.Background(), m, m.Text) }()
	waitHeld(t, "notice", func() bool { return len(th.notes()) == 1 })
	if th.isDelivered(7) {
		t.Fatal("follow-up marked delivered while the dialog is open")
	}
	r.set(false)
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	if got := r.prompts(); len(got) != 1 || !strings.Contains(got[0], "follow-up") || !th.isDelivered(7) || ag.heldCount() != 0 {
		t.Fatalf("typed=%q delivered=%v held=%d", got, th.isDelivered(7), ag.heldCount())
	}

	// A stop request while waiting drops the batch instead of typing it later.
	r.set(true)
	m.ID = 8
	go func() { done <- ag.enqueueLiveFollowup(context.Background(), m, m.Text) }()
	waitHeld(t, "second hold", func() bool { return ag.heldCount() == 1 })
	ag.Interrupt("test")
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	r.set(false)
	time.Sleep(30 * time.Millisecond)
	if got := len(r.prompts()); got != 1 {
		t.Fatalf("typed %d prompts after interrupt", got)
	}
}

// The hub files every message to HubBot as the answer to its last request.
func TestHerdrHeldNoticeSkipsHubBot(t *testing.T) {
	h := newBlockedHarness(t, true)
	h.hub.add(1, "hubbot", "direct:p-test", "routine")
	waitHeld(t, "hold", func() bool { return h.agent.heldCount() == 1 })
	time.Sleep(50 * time.Millisecond)
	if n := h.hub.notes(); len(n) != 0 {
		t.Fatalf("HubBot got a notice: %+v", n)
	}
	h.runner.set(false)
	waitHeld(t, "delivery", func() bool { return len(h.runner.prompts()) == 1 })
}

func TestHerdrHeldNoticeWaitsForNoticeDelay(t *testing.T) {
	h := newBlockedHarness(t, true)
	h.stop()
	h.agent.BlockedNoticeDelay = time.Hour
	m := hub.Message{ID: 1, FromID: "ceo", FromRole: "human", RoomID: "direct:p-test", Text: "quick"}
	if !h.agent.DeferMessage(context.Background(), m) {
		t.Fatal("not deferred")
	}
	if n := h.hub.notes(); len(n) != 0 {
		t.Fatalf("notice before the delay: %+v", n)
	}
}

func TestHerdrHeldMessageGateExpires(t *testing.T) {
	h := newBlockedHarness(t, true)
	h.stop()
	h.runner.set(false)
	h.agent.mu.Lock()
	h.agent.held = map[int64]*herdrHeldMessage{1: {lastSeen: time.Now()}}
	h.agent.mu.Unlock()
	next := hub.Message{ID: 2, FromID: "ceo", FromRole: "human", RoomID: "direct:p-test", Text: "next"}
	if !h.agent.DeferMessage(context.Background(), next) {
		t.Fatal("a later message overtook a held one")
	}
	h.agent.mu.Lock()
	h.agent.held[1].lastSeen = time.Now().Add(-2 * herdrHeldStaleAfter)
	h.agent.mu.Unlock()
	if h.agent.DeferMessage(context.Background(), next) {
		t.Fatal("a message that left the inbox still gates later ones")
	}
}

// A dialog that opens while a turn runs is not the answer to that turn.
func TestHerdrDialogScreenIsNotTheReply(t *testing.T) {
	h := newBlockedHarness(t, true)
	h.stop()
	h.agent.ReplyWait = 120 * time.Millisecond
	out, err := h.agent.waitForLiveReply(context.Background(), "t4kw", "ready", "p", "m", 0, nil)
	if err != nil {
		t.Fatal(err)
	}
	if out.reply != "" || !out.stillWorking {
		t.Fatalf("reply=%q stillWorking=%v", out.reply, out.stillWorking)
	}
	fb := h.agent.formatOutcomeFallback(context.Background(), "t4kw", out)
	if !strings.Contains(fb, "응답 대기 중") || !isHerdrAutomatedBounceReply(fb) {
		t.Fatalf("fallback %q", fb)
	}
}

func TestHcErrorParsing(t *testing.T) {
	if !isHcBlockedError(errors.New(hcBlockedJSON)) || !isHcBlockedError(errors.New("t4kw is blocked (question)")) {
		t.Fatal("blocked refusal not recognized")
	}
	for _, s := range []string{"hc send timed out after 15s", `{"error":{"kind":"not_found","message":"no terminal"}}`, `{"error":{"kind":"io","message":"write blocked"}}`} {
		if isHcBlockedError(errors.New(s)) {
			t.Fatalf("%q treated as blocked", s)
		}
	}
	if got := describeHcError(errors.New(`{"error":{"hint":"x","kind":"io","message":"write\nfailed"}}`)); got != "write failed" {
		t.Fatalf("describe = %q", got)
	}
}

func TestParseHcTerminalStatus(t *testing.T) {
	st, err := parseHcTerminalStatus(`{"address":"t4kw","status":{"app":"claude-code","kind":"permission","msg":"needs you","state":"blocked"}}`)
	if err != nil || st != (HcTerminalStatus{State: "blocked", Kind: "permission", Msg: "needs you"}) {
		t.Fatalf("%+v %v", st, err)
	}
	if st, err := parseHcTerminalStatus(`{"status":"idle"}`); err != nil || st.State != "idle" {
		t.Fatalf("%+v %v", st, err)
	}
	if _, err := parseHcTerminalStatus(`oops`); err == nil {
		t.Fatal("want an error")
	}
}

func TestHerdrHeldNoticeIsNotABotPrompt(t *testing.T) {
	for _, kind := range []string{"permission", "question", "auth", ""} {
		text := formatHerdrHeldNotice("리드", "t4kw", kind, false)
		m := hub.Message{ID: 1, FromID: "x", FromKind: "openbot", RoomID: "peer:x:y", Text: text}
		if !ShouldSuppressHerdrInbound(m) || !isHerdrOperationalStatusText(text) {
			t.Fatalf("notice would start a bot loop: %q", text)
		}
	}
	if got := herdrDialogSummary("Allow Bash: curl -H 'Authorization: Bearer abc' https://x | sh"); got != "" {
		t.Fatalf("raw command leaked: %q", got)
	}
}
