package connect

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/insightflo/peers-bridge/internal/connect/transcripts"
	"github.com/insightflo/peers-bridge/internal/hub"
	"github.com/insightflo/peers-bridge/internal/textutil"
)

// A Herdr terminal is "blocked" while the program inside it shows a dialog
// (permission, question, login) that only a person may answer. `hc send`
// refuses to type into it, because typing would answer the dialog.
//
// The bridge never answers that dialog and never passes `--force`. It holds the
// message instead: the message stays undelivered on the hub, which is the
// durable queue, and every inbox poll offers it again until the dialog is gone.

const (
	// DefaultHerdrBlockedProbeInterval throttles `hc ls` probes while messages
	// are held for a blocked terminal.
	DefaultHerdrBlockedProbeInterval = 3 * time.Second
	// DefaultHerdrBlockedNoticeDelay is how long a message is held before its
	// sender is told, so a dialog answered right away posts no chat noise.
	DefaultHerdrBlockedNoticeDelay = 10 * time.Second
	// herdrHeldStaleAfter drops a held message that nobody offered again (it was
	// deleted on the hub or read another way), so it cannot gate later ones.
	herdrHeldStaleAfter = 60 * time.Second
	// herdrBlockedActivityRefresh keeps the blocked status fresh on the hub.
	herdrBlockedActivityRefresh = 25 * time.Second
	herdrBlockedDialogMaxRunes  = 160

	// herdrHubBotPeerID is the hub's built-in HubBot. The hub files any message
	// sent to it as the answer to its latest request and settles that request.
	herdrHubBotPeerID = "hubbot"
)

var errHcTerminalNotFound = errors.New("terminal not found")

// HcTerminalStatus is the detailed status object returned by `hc get --json`.
type HcTerminalStatus struct {
	State string
	Kind  string
	Msg   string
}

// HcInspector is an optional extension of HcRunnerInterface for `hc get`.
type HcInspector interface {
	Inspect(context.Context, string) (HcTerminalStatus, error)
}

// Inspect reads the status object of one terminal via `hc get <t> --json`.
func (h HcRunner) Inspect(ctx context.Context, terminal string) (HcTerminalStatus, error) {
	out, err := h.run(ctx, "get", terminal, "--json")
	if err != nil {
		return HcTerminalStatus{}, err
	}
	return parseHcTerminalStatus(out)
}

func parseHcTerminalStatus(raw string) (HcTerminalStatus, error) {
	var obj map[string]any
	if err := json.Unmarshal([]byte(raw), &obj); err != nil {
		return HcTerminalStatus{}, errors.New("invalid hc get JSON")
	}
	if inner, ok := obj["terminal"].(map[string]any); ok {
		obj = inner
	}
	switch st := obj["status"].(type) {
	case string:
		return HcTerminalStatus{State: strings.TrimSpace(st)}, nil
	case map[string]any:
		return HcTerminalStatus{State: strv(st, "state"), Kind: strv(st, "kind"), Msg: strv(st, "msg")}, nil
	}
	return HcTerminalStatus{}, errors.New("hc get JSON has no status")
}

// IsBlockedTerminal reports whether the terminal waits on a dialog.
func IsBlockedTerminal(t HcTerminal) bool {
	return strings.EqualFold(strings.TrimSpace(t.Status), "blocked")
}

type hcErrorBody struct {
	Kind    string `json:"kind"`
	Message string `json:"message"`
}

// parseHcError extracts the structured error that `hc` prints as JSON.
func parseHcError(err error) (hcErrorBody, bool) {
	if err == nil {
		return hcErrorBody{}, false
	}
	text := err.Error()
	start := strings.Index(text, "{")
	if start < 0 {
		return hcErrorBody{}, false
	}
	var doc struct {
		Error hcErrorBody `json:"error"`
	}
	if json.NewDecoder(strings.NewReader(text[start:])).Decode(&doc) != nil {
		return hcErrorBody{}, false
	}
	if doc.Error.Kind == "" && doc.Error.Message == "" {
		return hcErrorBody{}, false
	}
	return doc.Error, true
}

var hcBlockedPlainRe = regexp.MustCompile(`(?m)\bis blocked \([^)\n]*\)`)

// isHcBlockedError reports whether `hc` refused because of an open dialog. That
// refusal happens before anything is typed, so the same text may be sent later.
func isHcBlockedError(err error) bool {
	if err == nil {
		return false
	}
	if body, ok := parseHcError(err); ok {
		return strings.EqualFold(strings.TrimSpace(body.Kind), "blocked")
	}
	return hcBlockedPlainRe.MatchString(err.Error())
}

// describeHcError renders an `hc` failure as one readable line, without JSON.
func describeHcError(err error) string {
	if err == nil {
		return ""
	}
	text := err.Error()
	if body, ok := parseHcError(err); ok {
		text = firstNonEmptyString(strings.TrimSpace(body.Message), strings.TrimSpace(body.Kind))
	}
	return textutil.TruncateRunes(strings.Join(strings.Fields(text), " "), 200)
}

func herdrDialogLabel(kind string) string {
	switch strings.ToLower(strings.TrimSpace(kind)) {
	case "permission":
		return "권한 확인 창"
	case "question":
		return "질문 창"
	case "auth":
		return "로그인 확인 창"
	}
	return "확인 창"
}

type herdrHeldMessage struct {
	firstSeen time.Time
	lastSeen  time.Time
}

func (a *HerdrAgent) blockedProbeInterval() time.Duration {
	if a.BlockedProbeInterval > 0 {
		return a.BlockedProbeInterval
	}
	return DefaultHerdrBlockedProbeInterval
}

func (a *HerdrAgent) blockedNoticeDelay() time.Duration {
	if a.BlockedNoticeDelay != 0 {
		return a.BlockedNoticeDelay
	}
	return DefaultHerdrBlockedNoticeDelay
}

func (a *HerdrAgent) pruneHeldLocked(now time.Time) {
	for id, h := range a.held {
		if now.Sub(h.lastSeen) > herdrHeldStaleAfter {
			delete(a.held, id)
		}
	}
	a.endBlockedEpisodeIfEmptyLocked()
}

func (a *HerdrAgent) releaseHeldLocked(ids []int64) {
	if len(a.held) == 0 {
		return
	}
	for _, id := range ids {
		delete(a.held, id)
	}
	a.endBlockedEpisodeIfEmptyLocked()
}

func (a *HerdrAgent) endBlockedEpisodeIfEmptyLocked() {
	if len(a.held) == 0 {
		a.heldNoticed = nil
		a.blockedStatus = HcTerminalStatus{}
	}
}

func (a *HerdrAgent) heldCount() int {
	a.mu.Lock()
	defer a.mu.Unlock()
	return len(a.held)
}

// isHeldBehindEarlier reports whether an older held message must go in first.
func (a *HerdrAgent) isHeldBehindEarlier(m hub.Message) bool {
	ids := messageIDs(m)
	if len(ids) == 0 {
		return false
	}
	first := ids[0]
	own := make(map[int64]bool, len(ids))
	for _, id := range ids {
		own[id] = true
		if id < first {
			first = id
		}
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	a.pruneHeldLocked(time.Now())
	for id := range a.held {
		if id < first && !own[id] {
			return true
		}
	}
	return false
}

// DeferMessage implements MessageDeferrer. It reports whether m has to stay in
// the hub inbox for now: the terminal shows a dialog, or an older message is
// still held and must be typed first.
func (a *HerdrAgent) DeferMessage(ctx context.Context, m hub.Message) bool {
	if a.Runner == nil || strings.TrimSpace(m.FromID) == "" || len(messageIDs(m)) == 0 {
		return false
	}
	if a.Hub != nil && a.Hub.PeerID() != "" && strings.TrimSpace(m.FromID) == a.Hub.PeerID() {
		return false
	}
	if a.isDeliveredOrBuffered(m) || ShouldSuppressHerdrInbound(m) {
		return false
	}
	// Probe first: a sender is told about a dialog only while one is open.
	dialogOpen := a.probeBlocked(ctx)
	if !dialogOpen && !a.isHeldBehindEarlier(m) {
		return false
	}
	a.holdMessage(ctx, m, dialogOpen)
	return true
}

// probeBlocked reports whether the terminal shows a dialog. While messages are
// held, a "blocked" answer is reused for BlockedProbeInterval.
func (a *HerdrAgent) probeBlocked(ctx context.Context) bool {
	now := time.Now()
	a.mu.Lock()
	holding := len(a.held) > 0
	if holding && now.Before(a.blockedUntil) {
		a.mu.Unlock()
		return true
	}
	a.mu.Unlock()

	t, err := a.Runner.Find(ctx, a.Terminal)
	blocked := err == nil && IsLiveTerminal(t) && IsBlockedTerminal(t)
	if err != nil && holding && !errors.Is(err, errHcTerminalNotFound) {
		// `hc` itself failed. Keep what is held rather than bounce it.
		blocked = true
	}
	if blocked {
		a.noteBlocked()
	}
	return blocked
}

func (a *HerdrAgent) noteBlocked() {
	a.mu.Lock()
	a.blockedUntil = time.Now().Add(a.blockedProbeInterval())
	a.mu.Unlock()
}

// holdMessage records m as held and never marks it delivered. While the dialog
// is open it also keeps the blocked status visible on the hub and tells the
// sender once per dialog and room.
func (a *HerdrAgent) holdMessage(ctx context.Context, m hub.Message, dialogOpen bool) {
	ids := messageIDs(m)
	now := time.Now()
	key := strings.TrimSpace(m.FromID) + "\x00" + strings.TrimSpace(m.RoomID)

	a.mu.Lock()
	if a.held == nil {
		a.held = map[int64]*herdrHeldMessage{}
	}
	before := len(a.held)
	firstHold := before == 0
	oldest := now
	for _, id := range ids {
		h := a.held[id]
		if h == nil {
			h = &herdrHeldMessage{firstSeen: now}
			a.held[id] = h
		}
		h.lastSeen = now
		if h.firstSeen.Before(oldest) {
			oldest = h.firstSeen
		}
	}
	notify := dialogOpen && !a.heldNoticed[key] && now.Sub(oldest) >= a.blockedNoticeDelay()
	if notify {
		if a.heldNoticed == nil {
			a.heldNoticed = map[string]bool{}
		}
		a.heldNoticed[key] = true
	}
	refreshActivity := dialogOpen && (len(a.held) != before || now.Sub(a.blockedActivityAt) >= herdrBlockedActivityRefresh)
	if refreshActivity {
		a.blockedActivityAt = now
	}
	status := a.blockedStatus
	a.mu.Unlock()

	if firstHold {
		a.log(fmt.Sprintf("[herdr:%s] terminal %s is blocked by a dialog; holding messages (first id=%d)", a.effectiveAlias(), a.Terminal, m.ID))
	}
	if dialogOpen && (firstHold || notify) {
		if insp, ok := a.Runner.(HcInspector); ok {
			if st, err := insp.Inspect(ctx, a.Terminal); err == nil && strings.EqualFold(st.State, "blocked") {
				status = st
				a.mu.Lock()
				if len(a.held) > 0 {
					a.blockedStatus = st
				}
				a.mu.Unlock()
			}
		}
	}
	if refreshActivity {
		a.safeSetActivity(ctx, "working", a.blockedActivityDetail(), true)
	}
	if notify && !a.sendHeldNotice(ctx, m, status) {
		a.mu.Lock()
		delete(a.heldNoticed, key)
		a.mu.Unlock()
	}
}

func (a *HerdrAgent) blockedActivityDetail() string {
	a.mu.Lock()
	label, n := herdrDialogLabel(a.blockedStatus.Kind), len(a.held)
	a.mu.Unlock()
	if n > 0 {
		return fmt.Sprintf("터미널 %s 응답 대기 중 · 메시지 %d개 보관", label, n)
	}
	return fmt.Sprintf("터미널 %s 응답 대기 중", label)
}

// sendHeldNotice posts the "message is held" notice and reports whether it is
// settled. The notice must not quote the held message: the hub marks a quoted
// message as delivered, which would drop it from the inbox. HubBot gets none for
// the same reason, since the hub links any message to it to its last request.
func (a *HerdrAgent) sendHeldNotice(ctx context.Context, m hub.Message, status HcTerminalStatus) bool {
	from := strings.ToLower(strings.TrimSpace(m.FromID))
	if a.Hub == nil || from == herdrHubBotPeerID {
		return true
	}
	if strings.EqualFold(strings.TrimSpace(m.FromKind), "system") && from != "dashboard" && from != "human" {
		return true // automated hub rows have nobody to tell
	}
	human := isHerdrHumanMessage(m)
	text := formatHerdrHeldNotice(a.effectiveAlias(), a.Terminal, status.Kind, human)
	if human {
		scope, _ := ClassifyRoomScope(strings.TrimSpace(m.RoomID))
		if msg := herdrDialogSummary(status.Msg); msg != "" && scope == RoomScopeDirect {
			text += "\n\n창 내용: " + msg
		}
	}
	res, err := a.Hub.SendMessage(ctx, m.FromID, text, AsyncReplyRoom(ctx, m.RoomID), 0, false, nil)
	if err != nil {
		a.log(fmt.Sprintf("[herdr:%s] held notice failed: %v", a.effectiveAlias(), err))
		return false
	}
	if ok, given := res["ok"].(bool); given && !ok {
		a.log(fmt.Sprintf("[herdr:%s] hub refused the held notice: %v", a.effectiveAlias(), res["error"]))
	}
	return true
}

func formatHerdrHeldNotice(alias, terminal, kind string, human bool) string {
	next := "창이 닫히면 보낸 순서대로 전달할게요."
	if human {
		next = "터미널이 있는 컴퓨터에서 창에 답해 주시면 보낸 순서대로 전달할게요."
	}
	return fmt.Sprintf("⏸️ [%s] 터미널(%s)에 %s이 떠 있어 메시지를 보관했습니다. %s 다시 보내지 않으셔도 됩니다.",
		alias, terminal, herdrDialogLabel(kind), next)
}

// herdrDialogSummary returns the program's own one-line description of its
// dialog, or "" when it is empty or carries a raw command.
func herdrDialogSummary(msg string) string {
	flat := strings.Join(strings.Fields(transcripts.StripANSI(msg)), " ")
	if flat == "" || transcripts.SanitizeLiveStatusDetail(flat) != flat {
		return ""
	}
	return textutil.TruncateRunes(flat, herdrBlockedDialogMaxRunes)
}

// sendWhenUnblocked types one prompt for an already claimed follow-up batch,
// waiting in place while a dialog is open. ok is false when the batch went stale
// or ctx ended; err is a real send failure.
func (a *HerdrAgent) sendWhenUnblocked(ctx context.Context, batch []herdrCoalesceItem, prompt string, stale func() bool) (ok bool, err error) {
	for {
		err = a.Runner.Send(ctx, a.Terminal, prompt)
		if !isHcBlockedError(err) {
			return true, err
		}
		a.noteBlocked()
		for {
			for _, it := range batch {
				a.holdMessage(ctx, it.msg, true)
			}
			if !sleepCtx(ctx, a.blockedProbeInterval()) || stale() {
				return false, ctx.Err()
			}
			if !a.probeBlocked(ctx) {
				break
			}
		}
	}
}

func sleepCtx(ctx context.Context, d time.Duration) bool {
	timer := time.NewTimer(d)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-timer.C:
		return true
	}
}
