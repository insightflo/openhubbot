package connect

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/connect/transcripts"
	"github.com/insightflo/peers-bridge/internal/hub"
	"github.com/insightflo/peers-bridge/internal/textutil"
)

const (
	// DefaultHcCmdTimeout bounds individual `hc` CLI invocations so a hung
	// terminal daemon cannot deadlock the bridge context.
	DefaultHcCmdTimeout = 15 * time.Second

	// DefaultHerdrStatusSyncInterval is the default period for host `hc ls`
	// terminal status & summary synchronization.
	DefaultHerdrStatusSyncInterval = 30 * time.Second

	herdrRecentRepliesMax = 10
	herdrMaxFollowupTurns = 5

	// DefaultHerdrBgWatchTTL bounds idle inactivity before a post-turn
	// background follow-up watch expires (sliding window refreshed on progress).
	DefaultHerdrBgWatchTTL = 30 * time.Minute
	// DefaultHerdrBgWatchMaxDuration is the hard upper lifetime bound for a
	// sliding post-turn background follow-up watch.
	DefaultHerdrBgWatchMaxDuration = 6 * time.Hour
	// DefaultHerdrBgWatchMaxRelays bounds how many background follow-up replies
	// one watch may relay before it disarms.
	DefaultHerdrBgWatchMaxRelays = 40
	// DefaultHerdrBgWatchMaxSendRetries bounds retries of the same relayed event
	// after hub send errors, preventing timeout-after-delivery duplicate storms.
	DefaultHerdrBgWatchMaxSendRetries = 2
	// DefaultHerdrPostWaitSettleGrace is the minimum wall-clock grace window
	// after a clean early `hc wait` return so structured CLIs can flush final
	// transcript responses before settling empty.
	DefaultHerdrPostWaitSettleGrace = 15 * time.Second
	// herdrMinPostWaitTranscriptPolls requires at least this many transcript
	// poll cycles in postWaitMode before settling empty.
	herdrMinPostWaitTranscriptPolls = 4

	// herdrDirectReplyCheckLimit is the small room-message page the
	// "agent already replied directly" fallback guard reads (limit=10 keeps
	// the check fast).
	herdrDirectReplyCheckLimit = 10
	// herdrDirectReplyCheckTimeout bounds the whole fallback-guard room lookup
	// so a slow or remote hub can never add meaningful turn latency.
	herdrDirectReplyCheckTimeout = 3 * time.Second

	herdrMaxAgentFieldLength = 128
	herdrMaxHostAgentSpecs   = 200
)

var herdrBackoffSchedule = []time.Duration{
	1 * time.Second,
	2 * time.Second,
	5 * time.Second,
	15 * time.Second,
}

// HcRunner invokes the `hc` (Herdr) CLI binary with per-call timeouts.
type HcRunner struct {
	HcBin      string
	CmdTimeout time.Duration
}

func NewHcRunner(bin string) HcRunner {
	b := strings.TrimSpace(bin)
	if b == "" {
		b = "hc"
	}
	return HcRunner{HcBin: b, CmdTimeout: DefaultHcCmdTimeout}
}

func (h HcRunner) bin() string {
	if b := strings.TrimSpace(h.HcBin); b != "" {
		return b
	}
	return "hc"
}

func (h HcRunner) cmdTimeout() time.Duration {
	if h.CmdTimeout > 0 {
		return h.CmdTimeout
	}
	return DefaultHcCmdTimeout
}

func (h HcRunner) runWithTimeout(ctx context.Context, timeout time.Duration, args ...string) (string, error) {
	runCtx := ctx
	var cancel context.CancelFunc
	if timeout > 0 {
		runCtx, cancel = context.WithTimeout(ctx, timeout)
		defer cancel()
	}
	cmd := exec.CommandContext(runCtx, h.bin(), args...)
	var stdout, stderr bytes.Buffer
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr
	err := cmd.Run()
	if err != nil {
		if errors.Is(runCtx.Err(), context.DeadlineExceeded) && ctx.Err() == nil {
			sub := ""
			if len(args) > 0 {
				sub = args[0]
			}
			return "", fmt.Errorf("hc %s timed out after %s", sub, timeout)
		}
		detail := strings.TrimSpace(stderr.String())
		if detail == "" {
			detail = strings.TrimSpace(stdout.String())
		}
		if detail == "" {
			detail = err.Error()
		}
		return "", errors.New(detail)
	}
	return stdout.String(), nil
}

func (h HcRunner) run(ctx context.Context, args ...string) (string, error) {
	return h.runWithTimeout(ctx, h.cmdTimeout(), args...)
}

// HcTerminal describes a terminal returned by `hc ls --json`.
type HcTerminal struct {
	Address string
	Name    string
	Status  string
	State   string
	Cwd     string
	Agent   string
	Parent  string
	Where   string
}

// HcRunnerInterface is the minimal contract required by HerdrAgent and
// RunHerdrHost. Additional capabilities (List, Wait, Interrupt) are detected
// via optional interfaces (HcLister, HcWaiter, HcInterrupter) to remain 100%
// backward-compatible with existing test fakes.
type HcRunnerInterface interface {
	Find(context.Context, string) (HcTerminal, error)
	Read(context.Context, string, int) (string, error)
	Send(context.Context, string, string) error
}

// HcLister is an optional extension of HcRunnerInterface for listing all terminals.
type HcLister interface {
	List(context.Context) ([]HcTerminal, error)
}

// HcWaiter is an optional extension of HcRunnerInterface for `hc wait`.
type HcWaiter interface {
	Wait(context.Context, string, time.Duration) error
}

// HcInterrupter is an optional extension of HcRunnerInterface for `hc interrupt`.
type HcInterrupter interface {
	Interrupt(context.Context, string) error
}

func (h HcRunner) List(ctx context.Context) ([]HcTerminal, error) {
	out, err := h.run(ctx, "ls", "--json")
	if err != nil {
		return nil, err
	}
	var arr []map[string]any
	if json.Unmarshal([]byte(out), &arr) != nil {
		var obj map[string]any
		if json.Unmarshal([]byte(out), &obj) != nil {
			return nil, errors.New("invalid hc ls JSON")
		}
		arr, _ = obj["terminals"].([]map[string]any)
		if arr == nil {
			if raw, ok := obj["terminals"].([]any); ok {
				arr = []map[string]any{}
				for _, x := range raw {
					if m, ok := x.(map[string]any); ok {
						arr = append(arr, m)
					}
				}
			}
		}
	}
	out2 := make([]HcTerminal, 0, len(arr))
	for _, m := range arr {
		out2 = append(out2, HcTerminal{
			Address: strv(m, "address", "id"),
			Name:    strv(m, "name", "title"),
			Status:  strv(m, "status"),
			State:   strv(m, "state"),
			Cwd:     strv(m, "cwd"),
			Agent:   strv(m, "agent", "cli"),
			Parent:  strv(m, "parent"),
			Where:   strv(m, "where"),
		})
	}
	return out2, nil
}

func findTerminalInSlice(list []HcTerminal, ref string) (HcTerminal, bool) {
	want := strings.TrimSpace(ref)
	if want == "" {
		return HcTerminal{}, false
	}
	for _, t := range list {
		if t.Address == want {
			return t, true
		}
	}
	for _, t := range list {
		if t.Name == want {
			return t, true
		}
	}
	for _, t := range list {
		if strings.EqualFold(t.Address, want) || strings.EqualFold(t.Name, want) {
			return t, true
		}
	}
	return HcTerminal{}, false
}

func (h HcRunner) Find(ctx context.Context, ref string) (HcTerminal, error) {
	list, err := h.List(ctx)
	if err != nil {
		return HcTerminal{}, err
	}
	if t, ok := findTerminalInSlice(list, ref); ok {
		return t, nil
	}
	return HcTerminal{}, errHcTerminalNotFound
}

func (h HcRunner) Read(ctx context.Context, terminal string, lines int) (string, error) {
	return h.run(ctx, "read", terminal, "--lines", itoa(lines))
}

func (h HcRunner) Send(ctx context.Context, terminal, prompt string) error {
	_, err := h.run(ctx, "send", terminal, prompt)
	return err
}

// Wait runs `hc wait <terminal> --timeout <sec>` with a bounded process timeout.
func (h HcRunner) Wait(ctx context.Context, terminal string, timeout time.Duration) error {
	secs := int(timeout.Seconds())
	if secs < 1 {
		secs = 1
	}
	cmdTimeout := time.Duration(secs)*time.Second + h.cmdTimeout()
	_, err := h.runWithTimeout(ctx, cmdTimeout, "wait", terminal, "--timeout", strconv.Itoa(secs))
	return err
}

// Interrupt interrupts a running terminal via `hc interrupt <term>`, falling
// back to `hc keys <term> esc` on failure.
func (h HcRunner) Interrupt(ctx context.Context, terminal string) error {
	to := h.cmdTimeout()
	if to > 10*time.Second {
		to = 10 * time.Second
	}
	_, err := h.runWithTimeout(ctx, to, "interrupt", terminal)
	if err == nil {
		return nil
	}
	_, err2 := h.runWithTimeout(ctx, to, "keys", terminal, "esc")
	if err2 == nil {
		return nil
	}
	return fmt.Errorf("interrupt failed (%v); esc fallback failed (%w)", err, err2)
}

func itoa(n int) string {
	if n <= 0 {
		n = 200
	}
	return strconv.Itoa(n)
}

var forceRe = regexp.MustCompile(`(?i)^\s*(?:!!\s*|(?:!강제|\[예약\])(?:\s*[:：]?\s*|\s+|$)|(?:!force|/force|/queue)(?:[\s:：]+|$))`)

// StripForcePrefix reports whether text starts with a force/queue override
// prefix (`!!`, `!강제`, `[예약]`, `!force`, `/force`, `/queue`) and returns
// the cleaned remainder.
func StripForcePrefix(text string) (bool, string) {
	loc := forceRe.FindStringIndex(text)
	if loc == nil {
		return false, text
	}
	return true, strings.TrimSpace(text[loc[1]:])
}

func IsLiveTerminal(t HcTerminal) bool { return strings.EqualFold(t.State, "live") }

func IsBusyTerminal(t HcTerminal) bool {
	s := strings.ToLower(t.Status)
	return s == "working" || s == "running" || s == "busy"
}

var herdrDiscoverableAIAgents = map[string]struct{}{
	"antigravity": {},
	"agy":         {},
	"claude":      {},
	"codex":       {},
	"pi":          {},
	"gemini":      {},
	"devin":       {},
	"opencode":    {},
}

// HerdrResolveAgentCLI resolves a live terminal agent/binary name to a canonical
// CLI identifier using an exact allowlist only (no prefix or wildcard matching).
// Shells and unknown binaries return "".
func HerdrResolveAgentCLI(raw string) string {
	s := strings.TrimSpace(raw)
	if s == "" {
		return ""
	}
	base := strings.ToLower(filepath.Base(strings.ReplaceAll(s, "\\", "/")))
	for _, suffix := range []string{".exe", ".cmd", ".bat"} {
		if strings.HasSuffix(base, suffix) {
			base = strings.TrimSuffix(base, suffix)
			break
		}
	}
	switch base {
	case "claude", "claude-code", "claude-cli":
		return "claude"
	case "codex", "codex-cli", "openai-codex":
		return "codex"
	case "gemini", "gemini-cli":
		return "gemini"
	case "agy", "antigravity", "antigravity-cli":
		return "agy"
	case "pi", "pi-coding-agent":
		return "pi"
	case "devin", "devin-cli":
		return "devin"
	case "grok", "grok-cli":
		return "grok"
	case "opencode":
		return "opencode"
	default:
		return ""
	}
}

// IsDiscoverableHerdrTerminal reports whether t is a live, local, top-level
// interactive AI CLI terminal eligible for dynamic host discovery.
func IsDiscoverableHerdrTerminal(t HcTerminal) bool {
	if !IsLiveTerminal(t) {
		return false
	}
	addr := strings.TrimSpace(t.Address)
	if addr == "" || strings.Contains(addr, "/") {
		return false
	}
	if strings.TrimSpace(t.Parent) != "" {
		return false
	}
	agent := strings.ToLower(strings.TrimSpace(t.Agent))
	if canonical := HerdrResolveAgentCLI(agent); canonical != "" {
		agent = canonical
	}
	_, ok := herdrDiscoverableAIAgents[agent]
	return ok
}

func discoverHerdrAgentName(t HcTerminal) string {
	addr := strings.TrimSpace(t.Address)
	name := strings.TrimSpace(t.Name)
	if name == "" {
		if cwd := strings.TrimSpace(t.Cwd); cwd != "" {
			base := filepath.Base(cwd)
			if base != "" && base != "." && base != "/" {
				name = base
			}
		}
	}
	if name == "" {
		name = addr
	}
	if addr != "" && !strings.Contains(strings.ToLower(name), strings.ToLower(addr)) {
		name = fmt.Sprintf("%s (%s)", name, addr)
	}
	return textutil.TruncateRunes(name, herdrMaxAgentFieldLength)
}

func herdrCLINameForAgent(agent string) string {
	a := strings.ToLower(strings.TrimSpace(agent))
	if a == "" || a == "antigravity" {
		return "agy"
	}
	return a
}

func isHerdrHumanMessage(m hub.Message) bool {
	if strings.EqualFold(strings.TrimSpace(m.FromRole), "human") {
		return true
	}
	kind := strings.ToLower(strings.TrimSpace(m.FromKind))
	if kind == "system" || kind == "human" {
		return true
	}
	fromID := strings.ToLower(strings.TrimSpace(m.FromID))
	return fromID == "dashboard" || fromID == "human"
}

func isHerdrBotPeerMessage(m hub.Message) bool {
	if isHerdrHumanMessage(m) {
		return false
	}
	if strings.HasPrefix(strings.TrimSpace(m.RoomID), "peer:") {
		return true
	}
	role := strings.ToLower(strings.TrimSpace(m.FromRole))
	if role != "" && role != "human" {
		return true
	}
	kind := strings.ToLower(strings.TrimSpace(m.FromKind))
	return kind != "" && kind != "human" && kind != "system"
}

func isHerdrPeerBotWatchBlocked(fromKind, roomID string) bool {
	if strings.HasPrefix(strings.TrimSpace(roomID), "peer:") {
		return true
	}
	return isHerdrBotPeerMessage(hub.Message{FromKind: fromKind, RoomID: roomID})
}

func herdrMessageWatchFromKind(m hub.Message) string {
	if isHerdrHumanMessage(m) {
		if strings.EqualFold(strings.TrimSpace(m.FromKind), "system") {
			return "system"
		}
		return "human"
	}
	if kind := strings.TrimSpace(m.FromKind); kind != "" {
		return kind
	}
	if role := strings.TrimSpace(m.FromRole); role != "" {
		return role
	}
	return ""
}

var herdrSilentSentinels = []string{
	"NO_REPLY",
	"SILENT",
	"무응답",
	"침묵",
	"회신 불필요",
}

func IsHerdrSilentReply(text string) bool {
	s := strings.TrimSpace(text)
	if s == "" || strings.ContainsAny(s, "\r\n") || strings.Contains(s, "```") || strings.Contains(s, "~~~") {
		return false
	}
	punctuationStripped := false
	if strings.HasSuffix(s, ".") || strings.HasSuffix(s, "!") {
		s = strings.TrimSpace(s[:len(s)-1])
		punctuationStripped = true
	}
	if len(s) >= 2 {
		matched := false
		var inner string
		switch {
		case s[0] == '`' && s[len(s)-1] == '`':
			matched = true
			inner = s[1 : len(s)-1]
		case s[0] == '(' && s[len(s)-1] == ')':
			matched = true
			inner = s[1 : len(s)-1]
		case s[0] == '[' && s[len(s)-1] == ']':
			matched = true
			inner = s[1 : len(s)-1]
		}
		if matched {
			s = strings.TrimSpace(inner)
		}
	}
	if !punctuationStripped && (strings.HasSuffix(s, ".") || strings.HasSuffix(s, "!")) {
		s = strings.TrimSpace(s[:len(s)-1])
	}
	if s == "" || strings.ContainsAny(s, "\r\n") {
		return false
	}
	for _, sentinel := range herdrSilentSentinels {
		if strings.EqualFold(s, sentinel) {
			return true
		}
	}
	return false
}

func herdrStripAndDetectSilentReply(raw string, recentSent ...string) (string, bool) {
	trimmed := strings.TrimSpace(raw)
	if IsHerdrSilentReply(trimmed) {
		return trimmed, true
	}
	stripped := StripAlreadySentReply(trimmed, recentSent...)
	if IsHerdrSilentReply(stripped) {
		return stripped, true
	}
	return stripped, false
}

var herdrAutomatedBounceRes = []*regexp.Regexp{
	regexp.MustCompile(`^⚠️ \[[^\]\n]*\] 터미널\([^)\n]*\)에서 새 응답을 감지하지 못했습니다\.$`),
	regexp.MustCompile(`^⚠️ \[[^\]\n]*\] 터미널\([^)\n]*\) 응답 대기 실패:.*$`),
	regexp.MustCompile(`^⚠️ \[[^\]\n]*\] 터미널\([^)\n]*\) 전송 실패:.*$`),
	regexp.MustCompile(`^⚠️ \[[^\]\n]*\] 자동 재개 실행 실패:.*$`),
	regexp.MustCompile(`^⚠️ \[[^\]\n]*\] 자동 재개 응답이 비어 있습니다\.$`),
	regexp.MustCompile(`^⏳ \[[^\]\n]*\] 아직 작업 진행 중입니다(?: \([^)\n]*\))?\. 완료되면 바로 답변 보낼게요\.$`),
	regexp.MustCompile(`^⏳ \[[^\]\n]*\] 터미널\([^)\n]*\) 응답이 지연되고 있습니다 \(시간 초과\)\.$`),
	regexp.MustCompile(`^⏳ \[[^\]\n]*\] 현재 터미널\([^)\n]*\)에서 다른 작업 진행 중이라 바로 받기 어렵습니다\. 작업이 끝나면 다시 보내주세요 \(바로 보내려면 앞에 !! 또는 !force 입력\)\.$`),
	regexp.MustCompile(`^⏸️ \[[^\]\n]*\] 터미널\([^)\n]*\)에 [^\n]*창이 떠 있어 메시지를 보관했습니다\..*$`),
	regexp.MustCompile(`^📨 \[[^\]\n]*\] 메인 세션 작업 중이라 터미널\([^)\n]*\) 입력 대기열에 전달했습니다\. 현재 턴이 끝나면 이어서 답변할게요\.$`),
}

func isHerdrAutomatedBounceReply(text string) bool {
	for _, re := range herdrAutomatedBounceRes {
		if re.MatchString(text) {
			return true
		}
	}
	return false
}

func ShouldSuppressHerdrInbound(m hub.Message) bool {
	if !isHerdrBotPeerMessage(m) || len(m.Attachments) > 0 {
		return false
	}
	text := strings.ReplaceAll(m.Text, "\r\n", "\n")
	text = strings.ReplaceAll(text, "\r", "\n")
	if forceRe.MatchString(text) || strings.Contains(text, "```") || strings.Contains(text, "~~~") {
		return false
	}
	text = strings.TrimSpace(text)
	if text == "" {
		return false
	}
	nonEmpty := 0
	for _, paragraph := range strings.Split(text, "\n\n") {
		para := strings.TrimSpace(paragraph)
		if para == "" {
			continue
		}
		nonEmpty++
		if IsHerdrSilentReply(para) || isHerdrAutomatedBounceReply(para) {
			continue
		}
		return false
	}
	return nonEmpty > 0
}

func formatHerdrBusyReply(alias, terminal string) string {
	name := strings.TrimSpace(alias)
	if name == "" {
		name = strings.TrimSpace(terminal)
	}
	return fmt.Sprintf(
		"⏳ [%s] 현재 터미널(%s)에서 다른 작업 진행 중이라 바로 받기 어렵습니다. 작업이 끝나면 다시 보내주세요 (바로 보내려면 앞에 !! 또는 !force 입력).",
		name, terminal,
	)
}

// FormatHerdrPrompt formats an incoming hub message and optional local
// attachment file paths into the prompt injected into `hc send` / `agy -p`,
// returning `(prompt, promptMarker)` matching `herdr_bridge.py:461-503`.
func FormatHerdrPrompt(m hub.Message, localFiles []string) (string, string) {
	sender := firstNonEmptyString(
		strings.TrimSpace(m.FromAlias),
		strings.TrimSpace(m.FromDisplayName),
		strings.TrimSpace(m.FromID),
		"unknown",
	)
	marker := fmt.Sprintf("[peers-bridge · %s]", sender)
	bodyText := strings.TrimSpace(m.Text)

	parts := make([]string, 0, 4)
	if bodyText != "" {
		parts = append(parts, marker+" "+bodyText)
	} else {
		parts = append(parts, marker)
	}

	replyToText := strings.TrimSpace(m.ReplyToText)
	if replyToText != "" {
		quotedSender := firstNonEmptyString(strings.TrimSpace(m.ReplyToAlias), "이전 메시지")
		lines := strings.Split(strings.ReplaceAll(replyToText, "\r\n", "\n"), "\n")
		quotedLine := strings.TrimSpace(strings.Join(lines, " "))
		if rs := []rune(quotedLine); len(rs) > 200 {
			quotedLine = string(rs[:200])
		}
		parts = append(parts, fmt.Sprintf("(참고 인용 · %s: %s)", quotedSender, quotedLine))
	}

	if isHerdrBotPeerMessage(m) {
		parts = append(parts, "If human confirmation or approval is needed, call MCP request_approval or run `peers_client.py approval-request`, or send `[승인요청]` directly to the human operator.")
	}

	if len(localFiles) > 0 {
		attLines := make([]string, 0, len(localFiles)+1)
		attLines = append(attLines, "첨부파일:")
		for _, p := range localFiles {
			trimmed := strings.TrimSpace(p)
			if trimmed == "" {
				continue
			}
			attLines = append(attLines, fmt.Sprintf("- %s (%s)", trimmed, filepath.Base(trimmed)))
		}
		if len(attLines) > 1 {
			parts = append(parts, strings.Join(attLines, "\n"))
		}
	} else if m.LocalFileError != "" && len(m.Attachments) > 0 {
		attLines := []string{"첨부파일:"}
		for _, att := range m.Attachments {
			name := firstNonEmptyString(strings.TrimSpace(att.Name), att.ID, "attachment")
			attLines = append(attLines, fmt.Sprintf("- %s: 다운로드 실패 (%s)", name, m.LocalFileError))
		}
		parts = append(parts, strings.Join(attLines, "\n"))
	}

	return strings.Join(parts, "\n"), marker
}

func normalizeReplyWhitespace(s string) string { return strings.Join(strings.Fields(s), " ") }

// StripAlreadySentReply removes reply text that is only a repeat of a reply
// already sent to peers. It accepts several recent replies; the variadic form
// keeps the old one-string call sites source-compatible. Matching is tolerant
// to terminal whitespace reflow and to the beginning of an earlier reply having
// scrolled out of the visible terminal buffer.
func StripAlreadySentReply(reply string, recentSent ...string) string {
	r := strings.TrimSpace(reply)
	if r == "" {
		return ""
	}
	for _, sent := range recentSent {
		r = stripOneAlreadySent(r, strings.TrimSpace(sent))
		if r == "" {
			return ""
		}
	}
	return strings.TrimSpace(r)
}

type replyWordSpan struct {
	text       string
	start, end int
}

func replyWordSpans(s string) []replyWordSpan {
	out := []replyWordSpan{}
	start := -1
	for i, r := range s {
		if r == ' ' || r == '\t' || r == '\n' || r == '\r' {
			if start >= 0 {
				out = append(out, replyWordSpan{text: s[start:i], start: start, end: i})
				start = -1
			}
			continue
		}
		if start < 0 {
			start = i
		}
	}
	if start >= 0 {
		out = append(out, replyWordSpan{text: s[start:], start: start, end: len(s)})
	}
	return out
}

func sameWordSlice(a, b []replyWordSpan, ai, bi, n int) bool {
	if ai+n > len(a) || bi+n > len(b) {
		return false
	}
	for j := 0; j < n; j++ {
		if a[ai+j].text != b[bi+j].text {
			return false
		}
	}
	return true
}

func cutAfterWord(s string, spans []replyWordSpan, idx int) string {
	if idx < 0 || idx >= len(spans) {
		return ""
	}
	return strings.TrimSpace(s[spans[idx].end:])
}

func stripWordSequence(reply string, rws, sws []replyWordSpan, sentWords int, sentStart int) string {
	if sentWords <= 0 || sentStart+sentWords > len(sws) || len(rws) < sentWords {
		return reply
	}
	// Prefer the last occurrence: terminal output can quote or echo the same
	// text earlier, while the already-sent prefix is the latest full block.
	for i := len(rws) - sentWords; i >= 0; i-- {
		if sameWordSlice(rws, sws, i, sentStart, sentWords) {
			return cutAfterWord(reply, rws, i+sentWords-1)
		}
	}
	return reply
}

func stripOneAlreadySent(reply, sent string) string {
	r := strings.TrimSpace(reply)
	if sent == "" || r == "" {
		return r
	}
	if r == sent {
		return ""
	}
	if idx := strings.LastIndex(r, sent); idx >= 0 {
		return strings.TrimSpace(r[idx+len(sent):])
	}
	rws, sws := replyWordSpans(r), replyWordSpans(sent)
	if len(rws) == 0 || len(sws) == 0 {
		return r
	}
	if len(rws) == len(sws) && sameWordSlice(rws, sws, 0, 0, len(sws)) {
		return ""
	}
	if out := stripWordSequence(r, rws, sws, len(sws), 0); out != r {
		return out
	}
	// If the terminal buffer scrolled, only the tail of the previously sent
	// reply remains visible. Try long-to-short trailing word anchors, mirroring
	// the Python bridge's 160/100/60/36-character anchor behavior without
	// depending on byte offsets.
	for _, n := range []int{12, 8, 5, 3} {
		if len(sws) < n {
			continue
		}
		if out := stripWordSequence(r, rws, sws, n, len(sws)-n); out != r {
			return out
		}
	}
	return r
}

func ExtractHcReply(before, after string) string {
	b := strings.TrimSpace(before)
	a := strings.TrimSpace(after)
	if b == "" {
		return a
	}
	if strings.HasPrefix(a, b) {
		return strings.TrimSpace(strings.TrimPrefix(a, b))
	}
	linesA := strings.Split(a, "\n")
	linesB := strings.Split(b, "\n")
	if len(linesA) > len(linesB) {
		return strings.TrimSpace(strings.Join(linesA[len(linesB):], "\n"))
	}
	return a
}

// DefaultHerdrReplyRefiner strips ANSI escape codes, slices after promptMarker
// when echoed in `after`, and always falls back to ExtractHcReply(before, after)
// when promptMarker is absent in `after`.
func DefaultHerdrReplyRefiner(before, after, promptMarker string) string {
	cleanBefore := StripANSI(before)
	cleanAfter := StripANSI(after)
	marker := strings.TrimSpace(promptMarker)
	if marker != "" {
		if idx := strings.LastIndex(cleanAfter, marker); idx >= 0 {
			tail := cleanAfter[idx+len(marker):]
			if nl := strings.IndexByte(tail, '\n'); nl >= 0 {
				tail = tail[nl+1:]
			} else {
				tail = ""
			}
			if trimmed := strings.TrimSpace(tail); trimmed != "" {
				return trimmed
			}
		}
	}
	return ExtractHcReply(cleanBefore, cleanAfter)
}

// HerdrTranscriptState is the opaque state returned by a structured CLI
// transcript tracker (Track A integration seam).
type HerdrTranscriptState struct {
	Found             bool
	IsWorking         bool
	LiveStatus        string
	FinalReply        string
	LocalUserInput    bool
	NextCursor        any
	FinalEventID      string
	LastUserPrompt    string
	TurnStarted       bool
	SawUserInput      bool
	SawLocalUserInput bool
	UserInputCount    int
	HasMarkerLine     bool
	MarkerLineIdx     int
	Provider          string
	NextCursorPath    string
}

// HerdrTranscriptTracker is the Track A seam interface for reading structured
// CLI transcripts alongside live `hc` terminals without nominal type coupling.
type HerdrTranscriptTracker interface {
	SnapshotCursor(cliHint, cwd, conversationID string) any
	Poll(cursor any, promptMarker string) HerdrTranscriptState
	AdvanceCursor(cursor any, st HerdrTranscriptState) any
}

type herdrCoalesceItem struct {
	msg         hub.Message
	cleanedText string
}

type herdrFollowup struct {
	msg    hub.Message
	prompt string
	marker string
}

type herdrBgWatch struct {
	fromID             string
	fromKind           string
	roomID             string
	replyToID          int64
	cursor             any
	cursorPath         string
	marker             string
	turnGen            int64
	dispatchSeq        int64
	armedAt            time.Time
	expiresAt          time.Time
	maxExpiresAt       time.Time
	relaysLeft         int
	lastRelayedEventID string
	retryEventID       string
	retryCount         int
	// holdingActivity reports whether this watch currently pins the peer to
	// "working" via the ActivityStreamer background hold. A watch armed after a
	// completed reply stays passive (holdingActivity == false) so the peer shows
	// idle immediately while later background wakes are still detected.
	holdingActivity bool
}

type HerdrAgent struct {
	Hub                 *hub.Client
	Runner              HcRunnerInterface
	Terminal, Alias     string
	CLI                 string
	Cwd                 string
	ConversationID      string
	Summary             string
	AgyRunner           AgyRunner
	BusyPolicy          string
	QueueAck            bool
	CoalesceSec         float64
	AttachmentsDir      string
	ReplyWait           time.Duration
	ReplyPollInterval   time.Duration
	PostWaitSettleGrace time.Duration
	BgWatchTTL          time.Duration
	BgWatchMaxDuration  time.Duration
	BgWatchMaxRelays    int
	DisableBgWatch      bool
	Transcripts         HerdrTranscriptTracker
	ReplyRefiner        func(before, after, promptMarker string) string
	ScreenActivityFn    func(string) bool
	LiveStatusFn        func(string) string
	Activity            *ActivityStreamer
	Logger              func(string)

	// BlockedProbeInterval and BlockedNoticeDelay tune how messages are held
	// while the terminal shows a dialog (see herdr_blocked.go). A negative
	// BlockedNoticeDelay sends the notice right away.
	BlockedProbeInterval time.Duration
	BlockedNoticeDelay   time.Duration

	dispatchMu              sync.Mutex
	mu                      sync.Mutex
	recentReplies           []string
	deliveredIDs            map[int64]bool
	dispatching             bool
	dispatchingLive         bool
	dispatchSeq             int64
	bgWatch                 *herdrBgWatch
	interruptGen            int64
	coalesceGen             int64
	coalesceBuf             []herdrCoalesceItem
	coalesceBuffered        map[int64]bool
	coalesceDeadline        time.Time
	coalesceFlushing        bool
	coalesceInjecting       bool
	coalesceNotifyCh        chan struct{}
	pendingFollowups        []herdrFollowup
	lastSummary             string
	lastActivityState       string
	lastActivityDetail      string
	confirmedTranscriptPath string
	confirmedTranscriptCLI  string
	liveCLI                 string
	held                    map[int64]*herdrHeldMessage
	heldNoticed             map[string]bool
	blockedUntil            time.Time
	blockedActivityAt       time.Time
	blockedStatus           HcTerminalStatus
}

func (a *HerdrAgent) effectiveAlias() string {
	return firstNonEmptyString(strings.TrimSpace(a.Alias), strings.TrimSpace(a.Terminal), "herdr")
}

func (a *HerdrAgent) effectiveBusyPolicy() string {
	if strings.EqualFold(strings.TrimSpace(a.BusyPolicy), "queue") {
		return "queue"
	}
	return "reject"
}

func (a *HerdrAgent) bgWatchTTL() time.Duration {
	if a.BgWatchTTL > 0 {
		return a.BgWatchTTL
	}
	return DefaultHerdrBgWatchTTL
}

func (a *HerdrAgent) bgWatchMaxDuration() time.Duration {
	if a.BgWatchMaxDuration > 0 {
		return a.BgWatchMaxDuration
	}
	return DefaultHerdrBgWatchMaxDuration
}

func (a *HerdrAgent) bgWatchMaxRelays() int {
	if a.BgWatchMaxRelays > 0 {
		return a.BgWatchMaxRelays
	}
	return DefaultHerdrBgWatchMaxRelays
}

func (a *HerdrAgent) postWaitSettleGrace(pollInterval time.Duration) time.Duration {
	if a.PostWaitSettleGrace > 0 {
		return a.PostWaitSettleGrace
	}
	window := 4 * pollInterval
	if pollInterval < 200*time.Millisecond {
		if scaled := 6 * pollInterval; scaled > window {
			window = scaled
		}
		if window <= 0 {
			window = 40 * time.Millisecond
		}
		return window
	}
	if window < DefaultHerdrPostWaitSettleGrace {
		window = DefaultHerdrPostWaitSettleGrace
	}
	return window
}

// configuredCLI resolves the immutable configured a.CLI. Exact allowlist names
// canonicalize; unknown non-empty values keep their trimmed/lowercased form so
// legacy configured prefixes (e.g. "claude-*") retain their historical behavior.
// An empty configured CLI defaults to "agy".
func (a *HerdrAgent) configuredCLI() string {
	raw := strings.TrimSpace(a.CLI)
	if raw == "" {
		return "agy"
	}
	if resolved := HerdrResolveAgentCLI(raw); resolved != "" {
		return resolved
	}
	return strings.ToLower(raw)
}

func (a *HerdrAgent) effectiveCLILocked() string {
	if a.liveCLI != "" {
		return a.liveCLI
	}
	return a.configuredCLI()
}

func (a *HerdrAgent) effectiveCLI() string {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.effectiveCLILocked()
}

// effectiveConversationID returns the configured conversation id only while the
// live CLI still matches the configured CLI. After a live CLI switch the old
// conversation id belongs to a different CLI session and must not be reused.
func (a *HerdrAgent) effectiveConversationID() string {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.effectiveCLILocked() != a.configuredCLI() {
		return ""
	}
	return a.ConversationID
}

func (a *HerdrAgent) resolvedCLI() string {
	raw := strings.ToLower(strings.TrimSpace(a.effectiveCLI()))
	if raw == "" {
		return ""
	}
	base := strings.ToLower(filepath.Base(strings.ReplaceAll(raw, "\\", "/")))
	switch {
	case base == "agy" || strings.HasPrefix(base, "agy-") || base == "antigravity" || strings.HasPrefix(base, "antigravity-"):
		return "agy"
	case base == "claude" || strings.HasPrefix(base, "claude-"):
		return "claude"
	case base == "codex" || strings.HasPrefix(base, "codex-") || base == "openai-codex" || strings.HasPrefix(base, "openai-codex-"):
		return "codex"
	case base == "pi" || strings.HasPrefix(base, "pi-"):
		return "pi"
	case base == "gemini" || strings.HasPrefix(base, "gemini-"):
		return "gemini"
	case base == "opencode" || strings.HasPrefix(base, "opencode-"):
		return "opencode"
	default:
		return base
	}
}

func (a *HerdrAgent) confirmedTranscriptPathFor(cli string) string {
	if strings.TrimSpace(a.effectiveConversationID()) != "" {
		return ""
	}
	wantCLI := HerdrNormalizeCLIKind(cli)
	if wantCLI == "" {
		wantCLI = HerdrNormalizeCLIKind(a.resolvedCLI())
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.confirmedTranscriptPath == "" {
		return ""
	}
	if HerdrNormalizeCLIKind(a.confirmedTranscriptCLI) != wantCLI {
		return ""
	}
	return a.confirmedTranscriptPath
}

func (a *HerdrAgent) rememberConfirmedTranscript(cli, path string) {
	if strings.TrimSpace(a.effectiveConversationID()) != "" {
		return
	}
	path = strings.TrimSpace(path)
	if path == "" {
		return
	}
	normCLI := HerdrNormalizeCLIKind(cli)
	if normCLI == "" {
		normCLI = HerdrNormalizeCLIKind(a.resolvedCLI())
	}
	a.mu.Lock()
	a.confirmedTranscriptPath = path
	a.confirmedTranscriptCLI = normCLI
	a.mu.Unlock()
}

func (a *HerdrAgent) clearConfirmedTranscriptLocked() {
	a.confirmedTranscriptPath = ""
	a.confirmedTranscriptCLI = ""
}

func (a *HerdrAgent) clearConfirmedTranscript() {
	a.mu.Lock()
	a.clearConfirmedTranscriptLocked()
	a.mu.Unlock()
}

// reconcileLiveCLILocked aligns the agent's runtime CLI with the live terminal
// agent. Callers must hold a.mu and only reconcile while not dispatching. It
// clears the stale confirmed transcript, drops any armed background watch from
// the previous CLI, and reports whether the caller must release the peer's
// background activity pin after unlocking.
func (a *HerdrAgent) reconcileLiveCLILocked(liveAgent string) (switched bool, releaseActivity bool) {
	next := HerdrResolveAgentCLI(liveAgent)
	if next == "" || next == a.effectiveCLILocked() {
		return false, false
	}
	a.liveCLI = next
	a.clearConfirmedTranscriptLocked()
	hadWatch := a.bgWatch != nil
	a.bgWatch = nil
	return true, hadWatch
}

func isSupportedBgWatchProvider(provider string) bool {
	switch strings.ToLower(strings.TrimSpace(provider)) {
	case "agy", "claude", "codex", "pi", "gemini", "opencode":
		return true
	default:
		return false
	}
}

func (a *HerdrAgent) logBgWatchCleared(reason string) {
	a.log(fmt.Sprintf("[herdr-bgwatch] cleared alias=%s reason=%s", a.effectiveAlias(), reason))
}

func (a *HerdrAgent) activityPeerID() string {
	if a == nil || a.Hub == nil {
		return ""
	}
	return strings.TrimSpace(a.Hub.PeerID())
}

func (a *HerdrAgent) holdBgWatchActivity(ctx context.Context, phase string, until time.Time) {
	if a == nil || a.Activity == nil {
		return
	}
	peerID := a.activityPeerID()
	if peerID == "" {
		return
	}
	if strings.TrimSpace(phase) == "" {
		phase = "백그라운드 후속 작업 진행 중"
	}
	if !until.IsZero() {
		rem := time.Until(until)
		if rem <= 0 {
			until = a.Activity.now()
		} else {
			until = a.Activity.now().Add(rem)
		}
	}
	a.Activity.HoldBackground(ctx, peerID, phase, until)
}

func (a *HerdrAgent) releaseBgWatchActivity(ctx context.Context) {
	if a == nil || a.Activity == nil {
		return
	}
	peerID := a.activityPeerID()
	if peerID == "" {
		return
	}
	a.Activity.ReleaseBackground(ctx, peerID)
}

func (a *HerdrAgent) refreshBgWatchExpiryLocked(w *herdrBgWatch, now time.Time) {
	if w == nil {
		return
	}
	next := now.Add(a.bgWatchTTL())
	if !w.maxExpiresAt.IsZero() && next.After(w.maxExpiresAt) {
		next = w.maxExpiresAt
	}
	if next.After(w.expiresAt) {
		w.expiresAt = next
	}
}

func (a *HerdrAgent) canUseAgyFallback() bool {
	if a.AgyRunner == nil {
		return false
	}
	return a.effectiveCLI() == "agy"
}

func (a *HerdrAgent) log(msg string) {
	if a.Logger != nil {
		a.Logger(msg)
	}
}

func (a *HerdrAgent) broadcastCoalesceLocked() {
	if a.coalesceNotifyCh != nil {
		close(a.coalesceNotifyCh)
		a.coalesceNotifyCh = nil
	}
}

func (a *HerdrAgent) coalesceNotifyChanLocked() <-chan struct{} {
	if a.coalesceNotifyCh == nil {
		a.coalesceNotifyCh = make(chan struct{})
	}
	return a.coalesceNotifyCh
}

func (a *HerdrAgent) Interrupt(reason string) {
	a.mu.Lock()
	a.interruptGen++
	a.coalesceGen++
	hadWatch := a.bgWatch != nil
	a.bgWatch = nil
	cleared := append([]herdrCoalesceItem(nil), a.coalesceBuf...)
	a.coalesceBuf = nil
	a.pendingFollowups = nil
	for _, it := range cleared {
		for _, id := range messageIDs(it.msg) {
			delete(a.coalesceBuffered, id)
		}
	}
	a.broadcastCoalesceLocked()
	a.mu.Unlock()
	if hadWatch {
		a.logBgWatchCleared("interrupted")
		a.releaseBgWatchActivity(context.Background())
	}

	for _, it := range cleared {
		a.markDelivered(context.Background(), it.msg)
	}

	if interrupter, ok := a.Runner.(HcInterrupter); ok && strings.TrimSpace(a.Terminal) != "" {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		err := interrupter.Interrupt(ctx, a.Terminal)
		cancel()
		if err != nil {
			a.log(fmt.Sprintf("[herdr:%s] interrupt (%s) error: %v", a.effectiveAlias(), reason, err))
		}
	}
	a.safeSetActivity(context.Background(), "idle", "", true)
}

func (a *HerdrAgent) recentReplySnapshot() []string {
	a.mu.Lock()
	defer a.mu.Unlock()
	return append([]string(nil), a.recentReplies...)
}

func (a *HerdrAgent) rememberReply(reply string) {
	r := strings.TrimSpace(reply)
	if r == "" {
		return
	}
	a.mu.Lock()
	a.recentReplies = append(a.recentReplies, r)
	if len(a.recentReplies) > herdrRecentRepliesMax {
		a.recentReplies = append([]string(nil), a.recentReplies[len(a.recentReplies)-herdrRecentRepliesMax:]...)
	}
	a.mu.Unlock()
}

func (a *HerdrAgent) isDeliveredOrBuffered(m hub.Message) bool {
	ids := messageIDs(m)
	if len(ids) == 0 {
		return false
	}
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, id := range ids {
		if a.deliveredIDs[id] || a.coalesceBuffered[id] {
			return true
		}
	}
	return false
}

func (a *HerdrAgent) markDelivered(ctx context.Context, m hub.Message) {
	ids := messageIDs(m)
	if len(ids) == 0 {
		return
	}
	toMark := make([]int64, 0, len(ids))
	a.mu.Lock()
	if a.deliveredIDs == nil {
		a.deliveredIDs = map[int64]bool{}
	}
	if len(a.deliveredIDs) > 2048 {
		a.deliveredIDs = map[int64]bool{}
	}
	for _, id := range ids {
		if !a.deliveredIDs[id] {
			a.deliveredIDs[id] = true
			toMark = append(toMark, id)
		}
	}
	a.releaseHeldLocked(ids)
	a.mu.Unlock()

	if a.Hub == nil || len(toMark) == 0 {
		return
	}
	for _, id := range toMark {
		_ = a.Hub.MarkMessageDelivered(ctx, id)
	}
}

func (a *HerdrAgent) isDispatching() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.dispatching
}

func (a *HerdrAgent) isDispatchingLive() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.dispatching && a.dispatchingLive
}

// HasBackgroundWatch reports whether a post-turn background follow-up watch is
// currently armed. It is intentionally cheap so the host ticker can skip idle
// children without touching transcripts or the hub.
func (a *HerdrAgent) HasBackgroundWatch() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.bgWatch != nil
}

// isHoldingBgWatchActivity reports whether an armed background follow-up watch
// currently pins the peer to "working".
//
// A PASSIVE watch (holdingActivity == false) stays armed so future background
// subagent wakes are still detected and relayed, but it must NOT swallow idle
// activity updates: in production `peers connect --herdr` always runs with
// ActivityStreamer attached, and HasBackgroundWatch() is true for passive
// watches too, so gating idle on HasBackgroundWatch() left the peer stuck on
// "working" on the hub after every completed reply.
func (a *HerdrAgent) isHoldingBgWatchActivity() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.bgWatch != nil && a.bgWatch.holdingActivity
}

// PollBackgroundFollowup polls the pinned agy transcript for one armed
// background follow-up watch and relays at most one newly completed reply.
// Any local/user input, transcript path drift, interrupt, newer dispatch, TTL
// expiry, or relay budget exhaustion disarms the watch privacy-first.
func (a *HerdrAgent) PollBackgroundFollowup(ctx context.Context) bool {
	if a.isDispatching() || a.Transcripts == nil || a.Hub == nil {
		return false
	}

	a.mu.Lock()
	w := a.bgWatch
	if w == nil {
		a.mu.Unlock()
		return false
	}
	watch := *w
	clearReason := ""
	now := time.Now()
	switch {
	case isHerdrPeerBotWatchBlocked(watch.fromKind, watch.roomID):
		clearReason = "peer_bot_blocked"
	case watch.turnGen != a.interruptGen:
		clearReason = "interrupted"
	case watch.dispatchSeq != a.dispatchSeq:
		clearReason = "new_dispatch"
	case now.After(watch.expiresAt) || (!watch.maxExpiresAt.IsZero() && now.After(watch.maxExpiresAt)):
		clearReason = "expired"
	case watch.relaysLeft <= 0:
		clearReason = "max_relays"
	case watch.cursorPath == "":
		clearReason = "empty_cursor_path"
	}
	if clearReason != "" {
		a.bgWatch = nil
	}
	a.mu.Unlock()
	if clearReason != "" {
		a.logBgWatchCleared(clearReason)
		a.releaseBgWatchActivity(ctx)
		return false
	}

	if !a.dispatchMu.TryLock() {
		return false
	}
	defer a.dispatchMu.Unlock()

	a.mu.Lock()
	valid := a.bgWatch == w &&
		w.turnGen == a.interruptGen &&
		w.dispatchSeq == a.dispatchSeq &&
		!a.dispatching
	if valid {
		watch = *w
	}
	a.mu.Unlock()
	if !valid {
		return false
	}

	clearWatch := func(reason string) {
		cleared := false
		a.mu.Lock()
		if a.bgWatch == w {
			a.bgWatch = nil
			cleared = true
		}
		a.mu.Unlock()
		if cleared {
			a.logBgWatchCleared(reason)
			a.releaseBgWatchActivity(ctx)
		}
	}

	st := a.Transcripts.Poll(watch.cursor, watch.marker)
	if !st.Found {
		return false
	}
	nextPath := strings.TrimSpace(st.NextCursorPath)
	if nextPath == "" {
		nextPath = HerdrTranscriptCursorPath(st.NextCursor)
	}
	if nextPath != "" && nextPath != watch.cursorPath {
		clearWatch("path_drift")
		return false
	}

	if watch.marker == "" {
		if st.LocalUserInput || st.SawLocalUserInput || st.SawUserInput || st.UserInputCount > 0 || strings.TrimSpace(st.LastUserPrompt) != "" {
			clearWatch("local_user_input")
			return false
		}
	} else if st.LocalUserInput || st.SawLocalUserInput || st.UserInputCount > 1 {
		clearWatch("local_user_input")
		return false
	}

	if st.IsWorking {
		var refreshedUntil time.Time
		a.mu.Lock()
		if a.bgWatch == w {
			a.refreshBgWatchExpiryLocked(w, time.Now())
			refreshedUntil = w.expiresAt
			// Real live background execution is actively running again: pin the
			// peer to "working" with the live tool status.
			w.holdingActivity = true
		}
		a.mu.Unlock()
		if !refreshedUntil.IsZero() {
			a.holdBgWatchActivity(ctx, st.LiveStatus, refreshedUntil)
		}
		if st.LiveStatus != "" {
			a.safeSetActivity(ctx, "working", st.LiveStatus, false)
		}
		return false
	}
	if strings.TrimSpace(st.FinalReply) == "" {
		// A previously active follow-up went idle without emitting a new reply.
		// Drop the hold so the peer is never stuck on "백그라운드 후속 작업 진행 중".
		// Keep holding while marker != "" (initial timeout/still-working fallback
		// that has not produced its first real reply yet).
		releasedHold := false
		a.mu.Lock()
		if a.bgWatch == w && w.holdingActivity && w.marker == "" {
			w.holdingActivity = false
			releasedHold = true
		}
		a.mu.Unlock()
		if releasedHold {
			a.releaseBgWatchActivity(ctx)
			a.safeSetActivity(ctx, "idle", "", false)
		}
		return false
	}

	nextCur := a.Transcripts.AdvanceCursor(watch.cursor, st)
	advanceOnly := func() {
		a.mu.Lock()
		if a.bgWatch == w {
			w.cursor = nextCur
			w.marker = ""
			w.retryEventID = ""
			w.retryCount = 0
		}
		a.mu.Unlock()
	}

	if st.FinalEventID != "" && st.FinalEventID == watch.lastRelayedEventID {
		advanceOnly()
		return false
	}
	reply, silent := herdrStripAndDetectSilentReply(strings.TrimSpace(st.FinalReply), a.recentReplySnapshot()...)
	if silent {
		releaseHold := false
		a.mu.Lock()
		if a.bgWatch == w {
			w.cursor = nextCur
			w.marker = ""
			w.lastRelayedEventID = st.FinalEventID
			w.retryEventID = ""
			w.retryCount = 0
			if w.holdingActivity {
				w.holdingActivity = false
				releaseHold = true
			}
		}
		a.mu.Unlock()
		if releaseHold {
			a.releaseBgWatchActivity(ctx)
			a.safeSetActivity(ctx, "idle", "", false)
		}
		return false
	}
	if strings.TrimSpace(reply) == "" {
		advanceOnly()
		return false
	}
	reply = FormatChatFriendlyReply(reply)

	a.mu.Lock()
	canSend := a.bgWatch == w &&
		w.turnGen == a.interruptGen &&
		w.dispatchSeq == a.dispatchSeq &&
		!a.dispatching
	a.mu.Unlock()
	if !canSend {
		return false
	}

	_, err := a.Hub.SendMessage(ctx, watch.fromID, reply, watch.roomID, watch.replyToID, false, nil)
	if err == nil {
		a.rememberReply(reply)
		exhausted := false
		a.mu.Lock()
		if a.bgWatch == w {
			w.cursor = nextCur
			w.marker = ""
			w.lastRelayedEventID = st.FinalEventID
			w.retryEventID = ""
			w.retryCount = 0
			w.relaysLeft--
			// The follow-up reply was just delivered: never keep the peer
			// visibly "working" after sending it, even with relays left. The
			// watch stays armed passively so later background wakes are relayed.
			w.holdingActivity = false
			if w.relaysLeft <= 0 {
				a.bgWatch = nil
				exhausted = true
			} else {
				a.refreshBgWatchExpiryLocked(w, time.Now())
			}
		}
		a.mu.Unlock()
		if exhausted {
			a.logBgWatchCleared("max_relays")
		}
		a.releaseBgWatchActivity(ctx)
		a.safeSetActivity(ctx, "idle", "", false)
		return true
	}

	eventKey := st.FinalEventID
	if eventKey == "" {
		eventKey = "reply:" + normalizeReplyWhitespace(reply)
	}
	capped := false
	a.mu.Lock()
	if a.bgWatch == w {
		if w.retryEventID != eventKey {
			w.retryEventID = eventKey
			w.retryCount = 0
		}
		w.retryCount++
		if w.retryCount >= DefaultHerdrBgWatchMaxSendRetries {
			w.cursor = nextCur
			w.marker = ""
			if st.FinalEventID != "" {
				w.lastRelayedEventID = st.FinalEventID
			}
			w.retryEventID = ""
			w.retryCount = 0
			capped = true
		}
	}
	a.mu.Unlock()
	if capped {
		a.log(fmt.Sprintf("[herdr:%s] background follow-up relay send failed %d times; advancing cursor to suppress duplicate storm: %v", a.effectiveAlias(), DefaultHerdrBgWatchMaxSendRetries, err))
	}
	return false
}

func (a *HerdrAgent) safeSetActivity(ctx context.Context, state, detail string, force bool) {
	if a.Hub == nil || a.Hub.PeerID() == "" {
		return
	}
	if a.Activity != nil {
		if state == "idle" && a.isHoldingBgWatchActivity() {
			return
		}
		if state == "working" && strings.TrimSpace(detail) != "" {
			a.Activity.Update(a.activityPeerID(), detail)
		}
	}
	a.mu.Lock()
	if !force && a.lastActivityState == state && a.lastActivityDetail == detail {
		a.mu.Unlock()
		return
	}
	a.mu.Unlock()

	actCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if _, err := a.Hub.SetActivity(actCtx, state, detail); err == nil {
		a.mu.Lock()
		a.lastActivityState = state
		a.lastActivityDetail = detail
		a.mu.Unlock()
	}
}

func (a *HerdrAgent) safeSetSummary(ctx context.Context, live bool) {
	if a.Hub == nil || a.Hub.PeerID() == "" {
		return
	}
	summary := EffectiveHerdrSummary(a.Summary, a.Terminal, live)
	a.mu.Lock()
	if a.lastSummary == summary {
		a.mu.Unlock()
		return
	}
	a.mu.Unlock()

	sumCtx, cancel := context.WithTimeout(ctx, 5*time.Second)
	defer cancel()
	if err := setHerdrPeerSummary(sumCtx, a.Hub, a.Hub.PeerID(), summary); err == nil {
		a.mu.Lock()
		a.lastSummary = summary
		a.mu.Unlock()
	}
}

func setHerdrPeerSummary(ctx context.Context, c *hub.Client, peerID, summary string) error {
	if c == nil || strings.TrimSpace(peerID) == "" {
		return nil
	}
	return c.JSON(ctx, "POST", "/set-summary", map[string]any{
		"id":      strings.TrimSpace(peerID),
		"summary": summary,
	}, nil)
}

func stageAttachmentFile(src, destDir, sanitizedName string) (string, error) {
	srcInfo, err := os.Stat(src)
	if err != nil {
		return "", err
	}
	if err := config.SecureDir(destDir); err != nil {
		return "", err
	}
	dest := filepath.Join(destDir, sanitizedName)
	if filepath.Clean(src) == filepath.Clean(dest) {
		return dest, nil
	}
	if dstInfo, err := os.Stat(dest); err == nil && dstInfo.Size() == srcInfo.Size() {
		return dest, nil
	}
	in, err := os.Open(src)
	if err != nil {
		return "", err
	}
	defer in.Close()

	part := dest + ".part"
	out, err := os.OpenFile(part, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0600)
	if err != nil {
		return "", err
	}
	if err := out.Chmod(0600); err != nil {
		_ = out.Close()
		_ = os.Remove(part)
		return "", err
	}
	if _, err := io.Copy(out, in); err != nil {
		_ = out.Close()
		_ = os.Remove(part)
		return "", err
	}
	if err := out.Close(); err != nil {
		_ = os.Remove(part)
		return "", err
	}
	if err := os.Rename(part, dest); err != nil {
		_ = os.Remove(part)
		return "", err
	}
	return dest, nil
}

func (a *HerdrAgent) prepareAttachments(ctx context.Context, m hub.Message) []string {
	files := append([]string(nil), m.LocalFiles...)
	if len(files) == 0 && len(m.Attachments) > 0 && a.Hub != nil {
		// Hub.DownloadAttachments takes value hub.Message (not pointer).
		if downloaded, err := a.Hub.DownloadAttachments(ctx, m); err == nil {
			files = downloaded
		}
	}
	if len(files) == 0 {
		return nil
	}
	stageRoot := strings.TrimSpace(a.AttachmentsDir)
	if stageRoot == "" {
		return files
	}
	stageRoot = config.ExpandPath(stageRoot)
	msgKey := "0"
	if m.ID > 0 {
		msgKey = strconv.FormatInt(m.ID, 10)
	}
	destDir := filepath.Join(stageRoot, msgKey)
	staged := make([]string, 0, len(files))
	for _, src := range files {
		trimmed := strings.TrimSpace(src)
		if trimmed == "" {
			continue
		}
		safeName := hub.SanitizeAttachmentName(filepath.Base(trimmed))
		dst, err := stageAttachmentFile(trimmed, destDir, safeName)
		if err != nil {
			staged = append(staged, trimmed)
			continue
		}
		staged = append(staged, dst)
	}
	return staged
}

func (a *HerdrAgent) buildTranscriptNeedle(marker, prompt string) string {
	for _, line := range strings.Split(prompt, "\n") {
		if s := strings.TrimSpace(line); s != "" {
			if rs := []rune(s); len(rs) > 96 {
				return string(rs[:96])
			}
			return s
		}
	}
	return strings.TrimSpace(marker)
}

func (a *HerdrAgent) refineReply(before, after, promptMarker string) string {
	if a.ReplyRefiner != nil {
		return strings.TrimSpace(a.ReplyRefiner(before, after, promptMarker))
	}
	return strings.TrimSpace(DefaultHerdrReplyRefiner(before, after, promptMarker))
}

func (a *HerdrAgent) replyPollInterval() time.Duration {
	if a.ReplyPollInterval > 0 {
		return a.ReplyPollInterval
	}
	return 500 * time.Millisecond
}

type herdrWaitOutcome struct {
	reply                string
	silent               bool
	timedOut             bool
	interrupted          bool
	stillWorking         bool
	liveDetail           string
	waitErr              error
	lastScreen           string
	nextCursor           any
	cursorAdvanced       bool
	finalEventID         string
	provider             string
	cursorPath           string
	timedOutStillWorking bool
	localUserInput       bool
	turnStarted          bool
	hasMarkerLine        bool
	markerLineIdx        int
}

type herdrTranscriptCursorPinner interface {
	PinCursorPath(cursor any, path string) any
}

type herdrTranscriptCursorRebinder interface {
	RebindCursorPath(cursor any, path string, lineIdx int, hasLineIdx bool) any
}

type herdrTranscriptPathSnapper interface {
	SnapshotCursorForPath(cliHint, cwd, conversationID, preferredPath string) any
}

func pinHerdrTranscriptCursorPath(tracker HerdrTranscriptTracker, cursor any, path string) any {
	path = strings.TrimSpace(path)
	if tracker == nil || cursor == nil || path == "" || HerdrTranscriptCursorPath(cursor) != "" {
		return cursor
	}
	if pinner, ok := tracker.(herdrTranscriptCursorPinner); ok {
		return pinner.PinCursorPath(cursor, path)
	}
	return cursor
}

func rebindHerdrTranscriptCursorPath(tracker HerdrTranscriptTracker, cursor any, path string, lineIdx int, hasLineIdx bool) any {
	path = strings.TrimSpace(path)
	if tracker == nil || cursor == nil || path == "" {
		return cursor
	}
	if rebinder, ok := tracker.(herdrTranscriptCursorRebinder); ok {
		return rebinder.RebindCursorPath(cursor, path, lineIdx, hasLineIdx)
	}
	return pinHerdrTranscriptCursorPath(tracker, cursor, path)
}

// herdrWaitTimedOut reports whether a reply wait ended because the wait window
// elapsed rather than because of a genuine `hc` failure. `hc wait` can surface
// the timeout as context.DeadlineExceeded (caller deadline) or as a process
// timeout string ("hc wait timed out after 30s"), and under CI scheduling
// jitter the local deadline can elapse at the same instant that `hc wait`
// returns. Both shapes must classify as a timeout so the ⏳ timeout/still-working
// fallback (and the bgWatch arming contract) never depends on which side of the
// race lands first; genuine non-timeout errors still fall through as hard
// failures.
func herdrWaitTimedOut(waitErr error, deadline time.Time) bool {
	if !time.Now().Before(deadline) {
		return true
	}
	if waitErr == nil {
		return false
	}
	if errors.Is(waitErr, context.DeadlineExceeded) {
		return true
	}
	msg := strings.ToLower(waitErr.Error())
	return strings.Contains(msg, "deadline exceeded") ||
		strings.Contains(msg, "timed out") ||
		strings.Contains(msg, "timeout")
}

func (a *HerdrAgent) waitForLiveReply(ctx context.Context, terminal, before, prompt, marker string, turnGen int64, txCursor any) (herdrWaitOutcome, error) {
	wait := a.ReplyWait
	if wait <= 0 {
		wait = 30 * time.Second
	}
	needle := a.buildTranscriptNeedle(marker, prompt)
	deadline := time.Now().Add(wait)
	pollInterval := a.replyPollInterval()

	var waitDone chan error
	var cancelWait context.CancelFunc
	if waiter, ok := a.Runner.(HcWaiter); ok {
		var waitCtx context.Context
		waitCtx, cancelWait = context.WithTimeout(ctx, wait)
		defer cancelWait()
		waitDone = make(chan error, 1)
		go func() {
			waitDone <- waiter.Wait(waitCtx, terminal, wait)
		}()
	}

	isInterrupted := func() bool {
		a.mu.Lock()
		defer a.mu.Unlock()
		return a.interruptGen != turnGen
	}

	// Unsupported live CLIs (e.g. devin/grok) have no transcript reader: never
	// pass a cursor (or an empty CLI hint) into transcript polling, otherwise
	// another session's transcript can bleed into this conversation.
	if eff := a.effectiveCLI(); eff != "" && HerdrNormalizeCLIKind(eff) == "" {
		txCursor = nil
	}

	provider := ""
	sawLocalInput := false
	unconfirmedLocalSeen := false
	cursorConfirmed := strings.TrimSpace(a.effectiveConversationID()) != ""
	sawTurnStarted := false
	markerLineIdx := 0
	hasMarkerLine := false
	transcriptPath := HerdrTranscriptCursorPath(txCursor)
	pinTranscriptPath := func(path string) {
		path = strings.TrimSpace(path)
		if path == "" || transcriptPath != "" {
			return
		}
		txCursor = pinHerdrTranscriptCursorPath(a.Transcripts, txCursor, path)
		transcriptPath = HerdrTranscriptCursorPath(txCursor)
		if transcriptPath == "" {
			// Custom trackers may use opaque cursors that cannot be mutated by the
			// default adapter. Keep the resolved path as outcome metadata even then;
			// PollBackgroundFollowup still verifies every poll against it.
			transcriptPath = path
		}
	}
	pollTranscript := func() (HerdrTranscriptState, bool) {
		if a.Transcripts == nil || txCursor == nil {
			return HerdrTranscriptState{}, false
		}
		st := a.Transcripts.Poll(txCursor, needle)
		if st.Provider != "" {
			provider = st.Provider
		}
		path := strings.TrimSpace(st.NextCursorPath)
		if path == "" {
			path = HerdrTranscriptCursorPath(st.NextCursor)
		}
		if st.Found && st.TurnStarted {
			sawTurnStarted = true
			cursorConfirmed = true
			unconfirmedLocalSeen = false
			if st.HasMarkerLine {
				hasMarkerLine = true
				markerLineIdx = st.MarkerLineIdx
			}
			if path != "" && path != transcriptPath {
				txCursor = rebindHerdrTranscriptCursorPath(a.Transcripts, txCursor, path, st.MarkerLineIdx, st.HasMarkerLine)
				transcriptPath = HerdrTranscriptCursorPath(txCursor)
				if transcriptPath == "" {
					transcriptPath = path
				}
				sawLocalInput = st.LocalUserInput || st.SawLocalUserInput
				a.rememberConfirmedTranscript(st.Provider, path)
			} else if path != "" {
				pinTranscriptPath(path)
				a.rememberConfirmedTranscript(st.Provider, path)
				if st.LocalUserInput || st.SawLocalUserInput {
					sawLocalInput = true
				}
			} else if st.LocalUserInput || st.SawLocalUserInput {
				sawLocalInput = true
			}
		} else {
			pinTranscriptPath(path)
			if st.LocalUserInput || st.SawLocalUserInput {
				if cursorConfirmed {
					sawLocalInput = true
				} else {
					unconfirmedLocalSeen = true
				}
			}
		}
		return st, st.Found
	}
	decorateOutcome := func(out herdrWaitOutcome) herdrWaitOutcome {
		if out.provider == "" {
			out.provider = provider
		}
		if out.cursorPath == "" {
			out.cursorPath = HerdrTranscriptCursorPath(out.nextCursor)
		}
		if out.cursorPath == "" {
			out.cursorPath = transcriptPath
		}
		out.timedOutStillWorking = out.timedOut && out.stillWorking
		out.localUserInput = out.localUserInput || sawLocalInput || (unconfirmedLocalSeen && !cursorConfirmed)
		out.turnStarted = out.turnStarted || sawTurnStarted
		if hasMarkerLine && !out.hasMarkerLine {
			out.hasMarkerLine = true
			out.markerLineIdx = markerLineIdx
		}
		return out
	}
	finalTranscriptOutcome := func(st HerdrTranscriptState, nextCur any, screen string) herdrWaitOutcome {
		reply := strings.TrimSpace(st.FinalReply)
		silent := false
		if silentReply, isSilent := herdrStripAndDetectSilentReply(reply, a.recentReplySnapshot()...); isSilent {
			reply = silentReply
			silent = true
		}
		return decorateOutcome(herdrWaitOutcome{
			reply:          reply,
			silent:         silent,
			lastScreen:     screen,
			nextCursor:     nextCur,
			cursorAdvanced: true,
			finalEventID:   st.FinalEventID,
			provider:       st.Provider,
		})
	}

	last := ""
	stableReads := 0
	lastScreen := before
	var lastTx HerdrTranscriptState
	var hasLastTx bool

	// A dialog opened mid-turn is not an answer: its text must not be scraped as
	// the reply, and the turn goes on once a person answers it.
	dialogOpen := func() bool {
		term, err := a.Runner.Find(ctx, terminal)
		if err != nil || !IsBlockedTerminal(term) {
			return false
		}
		a.safeSetActivity(ctx, "working", a.blockedActivityDetail(), false)
		return true
	}

	postWaitMode := false
	postWaitTranscriptPolls := 0
	postWaitSawTurnStarted := false
	var postWaitIdleDeadline time.Time
	settleWindow := func() time.Duration {
		window := a.postWaitSettleGrace(pollInterval)
		if rem := time.Until(deadline); rem < window {
			return rem
		}
		return window
	}
	notePostWaitActive := func() {
		if postWaitMode {
			postWaitIdleDeadline = time.Time{}
			postWaitTranscriptPolls = 0
		}
	}
	notePostWaitIdle := func() {
		if postWaitMode && postWaitIdleDeadline.IsZero() {
			if window := settleWindow(); window > 0 {
				postWaitIdleDeadline = time.Now().Add(window)
			}
		}
	}
	settleOutcome := func() (herdrWaitOutcome, bool) {
		if !postWaitMode || postWaitIdleDeadline.IsZero() || time.Now().Before(postWaitIdleDeadline) {
			return herdrWaitOutcome{}, false
		}
		if hasLastTx && lastTx.Found && postWaitTranscriptPolls < herdrMinPostWaitTranscriptPolls {
			return herdrWaitOutcome{}, false
		}
		// One final transcript check before settling empty.
		if st, ok := pollTranscript(); ok {
			lastTx, hasLastTx = st, true
			if st.IsWorking {
				notePostWaitActive()
				return herdrWaitOutcome{}, false
			}
			if !st.LocalUserInput && strings.TrimSpace(st.FinalReply) != "" {
				nextCur := a.Transcripts.AdvanceCursor(txCursor, st)
				return finalTranscriptOutcome(st, nextCur, lastScreen), true
			}
		}
		if unconfirmedLocalSeen && !cursorConfirmed {
			return decorateOutcome(herdrWaitOutcome{
				timedOut:   false,
				lastScreen: lastScreen,
				nextCursor: txCursor,
			}), true
		}
		// When postWaitMode skipped per-tick hc read in favor of direct
		// transcript polling, run one final hc read fallback before giving up.
		// This must not require a found transcript: screen-only terminals (bash
		// wrappers) can still hold the settled reply that extraction missed.
		if after, readErr := a.Runner.Read(ctx, terminal, 300); readErr == nil {
			lastScreen = after
			if a.ScreenActivityFn != nil && a.ScreenActivityFn(after) {
				notePostWaitActive()
				return herdrWaitOutcome{}, false
			}
			raw := a.refineReply(before, after, marker)
			if reply, silent := herdrStripAndDetectSilentReply(raw, a.recentReplySnapshot()...); strings.TrimSpace(reply) != "" {
				if dialogOpen() {
					notePostWaitActive()
					return herdrWaitOutcome{}, false
				}
				return decorateOutcome(herdrWaitOutcome{
					reply:      reply,
					silent:     silent,
					lastScreen: after,
					nextCursor: txCursor,
				}), true
			}
		}
		stillWorking := (hasLastTx && lastTx.IsWorking) || (a.ScreenActivityFn != nil && a.ScreenActivityFn(lastScreen))
		if !stillWorking {
			if term, err := a.Runner.Find(ctx, terminal); err == nil && (IsBusyTerminal(term) || IsBlockedTerminal(term)) {
				stillWorking = true
			}
		}
		if stillWorking {
			notePostWaitActive()
			return herdrWaitOutcome{}, false
		}
		liveDetail := ""
		if hasLastTx && lastTx.LiveStatus != "" {
			liveDetail = lastTx.LiveStatus
		} else if a.LiveStatusFn != nil {
			liveDetail = a.LiveStatusFn(lastScreen)
		}
		return decorateOutcome(herdrWaitOutcome{
			timedOut:   false,
			liveDetail: liveDetail,
			lastScreen: lastScreen,
			nextCursor: txCursor,
		}), true
	}

	for {
		if isInterrupted() {
			return decorateOutcome(herdrWaitOutcome{interrupted: true, lastScreen: lastScreen, nextCursor: txCursor}), nil
		}
		rem := time.Until(deadline)
		if rem <= 0 {
			break
		}
		step := pollInterval
		if step > rem {
			step = rem
		}
		timer := time.NewTimer(step)
		if waitDone != nil {
			select {
			case <-ctx.Done():
				timer.Stop()
				return herdrWaitOutcome{}, ctx.Err()
			case waitErr := <-waitDone:
				timer.Stop()
				if isInterrupted() {
					return decorateOutcome(herdrWaitOutcome{interrupted: true, lastScreen: lastScreen, nextCursor: txCursor}), nil
				}
				// Normalize the wait result once: a timeout-shaped error (or an
				// already-elapsed local deadline) is a timeout fallback, not a hard
				// failure, so waitHardErr stays nil for every timeout outcome below.
				if isHcBlockedError(waitErr) {
					waitErr = nil
				}
				waitTimedOut := herdrWaitTimedOut(waitErr, deadline)
				waitHardErr := waitErr
				if waitTimedOut {
					waitHardErr = nil
				}
				if st, ok := pollTranscript(); ok {
					lastTx, hasLastTx = st, true
					if st.LocalUserInput {
						if cursorConfirmed || st.TurnStarted {
							return decorateOutcome(herdrWaitOutcome{
								timedOut:   waitTimedOut,
								waitErr:    waitHardErr,
								lastScreen: lastScreen,
								nextCursor: a.Transcripts.AdvanceCursor(txCursor, st),
							}), nil
						}
						if waitErr == nil && !waitTimedOut {
							waitDone = nil
							postWaitMode = true
							postWaitTranscriptPolls = 0
							postWaitSawTurnStarted = false
							notePostWaitIdle()
							continue
						}
						return decorateOutcome(herdrWaitOutcome{
							timedOut:   waitTimedOut,
							waitErr:    waitHardErr,
							lastScreen: lastScreen,
							nextCursor: txCursor,
						}), nil
					}
					if !st.IsWorking && strings.TrimSpace(st.FinalReply) != "" {
						nextCur := a.Transcripts.AdvanceCursor(txCursor, st)
						return finalTranscriptOutcome(st, nextCur, lastScreen), nil
					}
				}
				if unconfirmedLocalSeen && !cursorConfirmed {
					if waitErr == nil && !waitTimedOut {
						waitDone = nil
						postWaitMode = true
						postWaitTranscriptPolls = 0
						postWaitSawTurnStarted = false
						notePostWaitIdle()
						continue
					}
					return decorateOutcome(herdrWaitOutcome{
						timedOut:   waitTimedOut,
						waitErr:    waitHardErr,
						lastScreen: lastScreen,
						nextCursor: txCursor,
					}), nil
				}
				after, readErr := a.Runner.Read(ctx, terminal, 300)
				if readErr == nil {
					lastScreen = after
					screenActive := a.ScreenActivityFn != nil && a.ScreenActivityFn(after)
					if screenActive && waitErr == nil && !waitTimedOut {
						// Clean early `hc wait` while a foreground spinner is still active:
						// settle before accepting any intermediate prose.
						waitDone = nil
						postWaitMode = true
						postWaitTranscriptPolls = 0
						postWaitSawTurnStarted = hasLastTx && lastTx.TurnStarted
						notePostWaitActive()
						continue
					}
					if !screenActive {
						raw := a.refineReply(before, after, marker)
						reply, silent := herdrStripAndDetectSilentReply(raw, a.recentReplySnapshot()...)
						if strings.TrimSpace(reply) != "" {
							if !waitTimedOut && dialogOpen() {
								waitDone = nil
								postWaitMode = true
								postWaitTranscriptPolls = 0
								postWaitSawTurnStarted = hasLastTx && lastTx.TurnStarted
								notePostWaitActive()
								continue
							}
							return decorateOutcome(herdrWaitOutcome{reply: reply, silent: silent, lastScreen: after, nextCursor: txCursor}), nil
						}
					}
				}
				stillWorking := (hasLastTx && lastTx.IsWorking) || (a.ScreenActivityFn != nil && a.ScreenActivityFn(lastScreen))
				liveDetail := ""
				if hasLastTx && lastTx.LiveStatus != "" {
					liveDetail = lastTx.LiveStatus
				} else if a.LiveStatusFn != nil {
					liveDetail = a.LiveStatusFn(lastScreen)
				}
				if waitErr == nil && !waitTimedOut {
					waitDone = nil
					postWaitMode = true
					postWaitTranscriptPolls = 0
					postWaitSawTurnStarted = hasLastTx && lastTx.TurnStarted
					if stillWorking {
						notePostWaitActive()
					} else {
						notePostWaitIdle()
					}
					continue
				}
				return decorateOutcome(herdrWaitOutcome{
					timedOut:     waitTimedOut,
					stillWorking: stillWorking,
					liveDetail:   liveDetail,
					waitErr:      waitHardErr,
					lastScreen:   lastScreen,
					nextCursor:   txCursor,
				}), nil
			case <-timer.C:
			}
		} else {
			select {
			case <-ctx.Done():
				timer.Stop()
				return herdrWaitOutcome{}, ctx.Err()
			case <-timer.C:
			}
		}

		if isInterrupted() {
			return decorateOutcome(herdrWaitOutcome{interrupted: true, lastScreen: lastScreen, nextCursor: txCursor}), nil
		}

		if st, ok := pollTranscript(); ok {
			prevTurnStarted := hasLastTx && lastTx.TurnStarted
			lastTx, hasLastTx = st, true
			if postWaitMode {
				postWaitTranscriptPolls++
			}
			if st.LocalUserInput {
				stableReads = 0
				last = ""
				if postWaitMode {
					notePostWaitIdle()
					if out, done := settleOutcome(); done {
						return out, nil
					}
				}
				continue
			}
			if st.IsWorking {
				notePostWaitActive()
				if st.LiveStatus != "" {
					a.safeSetActivity(ctx, "working", st.LiveStatus, false)
				}
				stableReads = 0
				last = ""
				continue
			}
			if postWaitMode && st.TurnStarted && !prevTurnStarted && !postWaitSawTurnStarted {
				// USER_INPUT just flushed during post-wait settle: grant a fresh
				// grace window for the final PLANNER_RESPONSE to flush too.
				postWaitSawTurnStarted = true
				notePostWaitActive()
			}
			if strings.TrimSpace(st.FinalReply) != "" {
				nextCur := a.Transcripts.AdvanceCursor(txCursor, st)
				return finalTranscriptOutcome(st, nextCur, lastScreen), nil
			}
			if postWaitMode {
				// Transcript is already found/pinned: poll it directly during the
				// post-wait settle window instead of running slow hc ls / hc read
				// subprocesses on every tick.
				notePostWaitIdle()
				if out, done := settleOutcome(); done {
					return out, nil
				}
				continue
			}
		}

		if unconfirmedLocalSeen && !cursorConfirmed {
			notePostWaitIdle()
			if out, done := settleOutcome(); done {
				return out, nil
			}
			stableReads = 0
			last = ""
			continue
		}

		term, termErr := a.Runner.Find(ctx, terminal)
		busy := termErr == nil && IsBusyTerminal(term)
		if termErr == nil && IsBlockedTerminal(term) {
			notePostWaitActive()
			a.safeSetActivity(ctx, "working", a.blockedActivityDetail(), false)
			stableReads = 0
			last = ""
			continue
		}
		after, readErr := a.Runner.Read(ctx, terminal, 300)
		if readErr != nil {
			notePostWaitIdle()
			if out, done := settleOutcome(); done {
				return out, nil
			}
			continue
		}
		lastScreen = after
		if a.ScreenActivityFn != nil && a.ScreenActivityFn(after) {
			notePostWaitActive()
			if a.LiveStatusFn != nil {
				if detail := strings.TrimSpace(a.LiveStatusFn(after)); detail != "" {
					a.safeSetActivity(ctx, "working", detail, false)
				}
			}
			stableReads = 0
			last = ""
			continue
		}
		raw := a.refineReply(before, after, marker)
		reply, silent := herdrStripAndDetectSilentReply(raw, a.recentReplySnapshot()...)
		if reply == "" {
			if busy {
				notePostWaitActive()
			} else {
				notePostWaitIdle()
			}
			if out, done := settleOutcome(); done {
				return out, nil
			}
			stableReads = 0
			last = reply
			continue
		}
		// A non-empty stable reply is never discarded solely because IsBusyTerminal
		// still reports a background shell job: the foreground screen is idle here
		// (ScreenActivityFn passed above), so busy only means "another job exists",
		// not "the agent is still writing this answer".
		if reply == last {
			stableReads++
		} else {
			stableReads = 0
			last = reply
		}
		// Require the same idle output on two consecutive reads so a partial
		// streaming answer is not returned as final.
		if stableReads >= 1 {
			return decorateOutcome(herdrWaitOutcome{reply: reply, silent: silent, lastScreen: after, nextCursor: txCursor}), nil
		}
	}

	if st, ok := pollTranscript(); ok {
		lastTx, hasLastTx = st, true
		if !st.IsWorking && !st.LocalUserInput && strings.TrimSpace(st.FinalReply) != "" {
			nextCur := a.Transcripts.AdvanceCursor(txCursor, st)
			return finalTranscriptOutcome(st, nextCur, lastScreen), nil
		}
	}

	stillWorking := (hasLastTx && lastTx.IsWorking) || (a.ScreenActivityFn != nil && a.ScreenActivityFn(lastScreen))
	blocked := false
	if term, err := a.Runner.Find(ctx, terminal); err == nil {
		blocked = IsBlockedTerminal(term)
		stillWorking = stillWorking || blocked || IsBusyTerminal(term)
	}
	liveDetail := ""
	if blocked {
		liveDetail = a.blockedActivityDetail()
	} else if hasLastTx && lastTx.LiveStatus != "" {
		liveDetail = lastTx.LiveStatus
	} else if a.LiveStatusFn != nil {
		liveDetail = a.LiveStatusFn(lastScreen)
	}
	return decorateOutcome(herdrWaitOutcome{
		timedOut:     true,
		stillWorking: stillWorking,
		liveDetail:   liveDetail,
		lastScreen:   lastScreen,
		nextCursor:   txCursor,
	}), nil
}

// herdrOperationalStatusShapeRe matches the bridge's own bracketed status
// lines (⏳/⏸️/⚠️/⚠/🚫/✅/📨 [alias] …) so they never count as direct replies.
var herdrOperationalStatusShapeRe = regexp.MustCompile(`^(?:⏳|⏸️|⚠️|⚠|🚫|✅|📨)\s*\[[^\]\n]+\]`)

// isHerdrOperationalStatusText reports whether every non-empty paragraph of
// text is one of this bridge's own operational status lines (fallback
// warnings, progress ticks, async dispatcher "접수했습니다" acks, or their
// coalesced combinations). Such messages are automated bookkeeping, never a
// direct agent reply, so they must not suppress the no-response warning.
func isHerdrOperationalStatusText(text string) bool {
	normalized := strings.ReplaceAll(text, "\r\n", "\n")
	normalized = strings.ReplaceAll(normalized, "\r", "\n")
	trimmed := strings.TrimSpace(normalized)
	if trimmed == "" {
		return true
	}
	nonEmpty := 0
	for _, paragraph := range strings.Split(trimmed, "\n\n") {
		para := strings.TrimSpace(paragraph)
		if para == "" {
			continue
		}
		nonEmpty++
		if herdrOperationalStatusShapeRe.MatchString(para) ||
			strings.HasPrefix(para, "⏳ 접수했습니다") ||
			isHerdrAutomatedBounceReply(para) {
			continue
		}
		return false
	}
	return nonEmpty > 0
}

// herdrMessageAfterIncoming reports whether a room message landed after the
// incoming message: message ids are monotonic, so `id > incoming id` is the
// primary signal; ISO-8601 `sent_at` is the fallback when no id is known.
func herdrMessageAfterIncoming(msg, incoming hub.Message) bool {
	if incoming.ID > 0 {
		return msg.ID > incoming.ID
	}
	sentAt := strings.TrimSpace(msg.SentAt)
	incomingAt := strings.TrimSpace(incoming.SentAt)
	if sentAt != "" && incomingAt != "" {
		return sentAt >= incomingAt
	}
	return false
}

// isOwnDirectReply reports whether msg was posted by this bridge's own peer
// as a substantive chat reply: from us (peer id or alias), non-empty text, not
// a system row, and not one of our own operational status lines.
func (a *HerdrAgent) isOwnDirectReply(msg hub.Message, peerID string) bool {
	if strings.EqualFold(strings.TrimSpace(msg.FromKind), "system") {
		return false
	}
	if strings.TrimSpace(msg.Text) == "" {
		return false
	}
	from := strings.TrimSpace(msg.FromID)
	fromAlias := strings.TrimSpace(msg.FromAlias)
	alias := strings.TrimSpace(a.effectiveAlias())
	own := (peerID != "" && from == peerID) ||
		(alias != "" && (from == alias || strings.EqualFold(fromAlias, alias)))
	if !own {
		return false
	}
	return !isHerdrOperationalStatusText(msg.Text)
}

// directReplyAlreadySent reports whether this bridge's own peer already posted
// a substantive (non-status) message to the reply room AFTER the incoming
// message arrived — e.g. the agent inside the terminal answered directly via
// `peers send` / POST /api/messages while the connector was still waiting on
// the terminal transcript. In that case every empty-response fallback warning
// would be false noise posted after the real reply, so callers suppress it.
// The check is tiny (limit=10, 200ms budget) and fail-safe: any transport or
// decode error keeps the legacy warning behavior.
func (a *HerdrAgent) directReplyAlreadySent(ctx context.Context, senderMsg hub.Message) bool {
	if a.Hub == nil {
		return false
	}
	roomID := strings.TrimSpace(AsyncReplyRoom(ctx, senderMsg.RoomID))
	if roomID == "" {
		return false
	}
	peerID := ""
	if pid := strings.TrimSpace(a.Hub.PeerID()); pid != "" {
		peerID = pid
	} else if alias := strings.TrimSpace(a.effectiveAlias()); alias != "" {
		peerID = alias
	}
	checkCtx, cancel := context.WithTimeout(ctx, herdrDirectReplyCheckTimeout)
	defer cancel()
	recent, err := a.Hub.RecentRoomMessages(checkCtx, roomID, herdrDirectReplyCheckLimit)
	if err != nil {
		a.log(fmt.Sprintf("[herdr:%s] direct-reply check failed; keeping no-response warning: %v", a.effectiveAlias(), err))
		return false
	}
	for _, msg := range recent {
		if !herdrMessageAfterIncoming(msg, senderMsg) {
			continue
		}
		if a.isOwnDirectReply(msg, peerID) {
			a.log(fmt.Sprintf("[herdr:%s] suppressed no-response warning: direct reply already sent (room=%s, msg=%d after %d)", a.effectiveAlias(), roomID, msg.ID, senderMsg.ID))
			return true
		}
	}
	return false
}

func (a *HerdrAgent) formatOutcomeFallbackForSender(ctx context.Context, terminal string, out herdrWaitOutcome, senderMsg hub.Message) string {
	if isHerdrBotPeerMessage(senderMsg) && out.waitErr == nil && !out.timedOut && !out.stillWorking {
		return ""
	}
	fb := a.formatOutcomeFallback(ctx, terminal, out)
	if fb == "" {
		return ""
	}
	if a.directReplyAlreadySent(ctx, senderMsg) {
		return ""
	}
	return fb
}

func (a *HerdrAgent) formatOutcomeFallback(ctx context.Context, terminal string, out herdrWaitOutcome) string {
	alias := a.effectiveAlias()
	// Never expose raw shell/orchestrator command dumps in a chat status line.
	liveDetail := transcripts.SanitizeLiveStatusDetail(out.liveDetail)
	// An instant "⏳ 접수했습니다" ack was already posted for this turn: suppress
	// the redundant second ⏳ status message, but keep real ⚠️ errors visible.
	ackSent := AsyncAckWasSent(ctx)
	if out.stillWorking {
		if ackSent {
			return ""
		}
		if liveDetail != "" {
			return fmt.Sprintf("⏳ [%s] 아직 작업 진행 중입니다 (%s). 완료되면 바로 답변 보낼게요.", alias, liveDetail)
		}
		return fmt.Sprintf("⏳ [%s] 아직 작업 진행 중입니다. 완료되면 바로 답변 보낼게요.", alias)
	}
	if out.waitErr != nil {
		return fmt.Sprintf("⚠️ [%s] 터미널(%s) 응답 대기 실패: %s", alias, terminal, describeHcError(out.waitErr))
	}
	if out.timedOut {
		if ackSent {
			return ""
		}
		return fmt.Sprintf("⏳ [%s] 터미널(%s) 응답이 지연되고 있습니다 (시간 초과).", alias, terminal)
	}
	return fmt.Sprintf("⚠️ [%s] 터미널(%s)에서 새 응답을 감지하지 못했습니다.", alias, terminal)
}

var (
	chatFileLinkRe      = regexp.MustCompile(`\[([^\]\n]+)\]\(file://[^)\s]*\)`)
	chatHeadingPrefixRe = regexp.MustCompile(`^\s{0,3}#{1,4}\s+`)
)

// FormatChatFriendlyReply normalizes an extracted Herdr reply for plain chat
// rooms without touching fenced code blocks: local Markdown file:// links
// collapse to their label (http/https links are preserved), heading prefixes are
// stripped, and runs of 3+ newlines collapse to a single blank line.
func FormatChatFriendlyReply(text string) string {
	if strings.TrimSpace(text) == "" {
		return text
	}
	lines := splitRawLines(text)
	out := make([]string, 0, len(lines))
	inFence := false
	seenContent := false
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		if strings.HasPrefix(trimmed, "```") || strings.HasPrefix(trimmed, "~~~") {
			inFence = !inFence
			out = append(out, line)
			continue
		}
		if inFence {
			out = append(out, line)
			continue
		}
		line = chatFileLinkRe.ReplaceAllString(line, "$1")
		if trimmed != "" {
			// Keep a leading title heading intact (it reads naturally in chat);
			// strip noisy in-body heading prefixes.
			if seenContent {
				line = chatHeadingPrefixRe.ReplaceAllString(line, "")
			}
			seenContent = true
		}
		// Collapse runs of blank lines outside fenced code blocks.
		if strings.TrimSpace(line) == "" && len(out) > 0 && strings.TrimSpace(out[len(out)-1]) == "" {
			continue
		}
		out = append(out, line)
	}
	return strings.Join(out, "\n")
}

func splitRawLines(s string) []string {
	s = strings.ReplaceAll(s, "\r\n", "\n")
	s = strings.ReplaceAll(s, "\r", "\n")
	return strings.Split(s, "\n")
}

func (a *HerdrAgent) enqueueLiveFollowup(ctx context.Context, m hub.Message, cleanedText string) error {
	if a.CoalesceSec <= 0 {
		a.mu.Lock()
		gen := a.coalesceGen
		if a.coalesceBuffered == nil {
			a.coalesceBuffered = map[int64]bool{}
		}
		for _, id := range messageIDs(m) {
			a.coalesceBuffered[id] = true
		}
		a.coalesceInjecting = true
		a.mu.Unlock()
		defer func() {
			a.mu.Lock()
			a.coalesceInjecting = false
			a.broadcastCoalesceLocked()
			a.mu.Unlock()
		}()
		return a.injectCoalescedFollowups(ctx, []herdrCoalesceItem{{msg: m, cleanedText: cleanedText}}, gen)
	}

	window := time.Duration(a.CoalesceSec * float64(time.Second))
	a.mu.Lock()
	gen := a.coalesceGen
	a.coalesceBuf = append(a.coalesceBuf, herdrCoalesceItem{msg: m, cleanedText: cleanedText})
	if a.coalesceBuffered == nil {
		a.coalesceBuffered = map[int64]bool{}
	}
	for _, id := range messageIDs(m) {
		a.coalesceBuffered[id] = true
	}
	a.coalesceDeadline = time.Now().Add(window)
	if a.coalesceFlushing {
		a.broadcastCoalesceLocked()
		a.mu.Unlock()
		return nil
	}
	a.coalesceFlushing = true
	a.mu.Unlock()

	var batch []herdrCoalesceItem
	for {
		a.mu.Lock()
		if a.coalesceGen != gen {
			a.coalesceFlushing = false
			a.broadcastCoalesceLocked()
			a.mu.Unlock()
			return nil
		}
		rem := time.Until(a.coalesceDeadline)
		if rem <= 0 {
			batch = append([]herdrCoalesceItem(nil), a.coalesceBuf...)
			a.coalesceBuf = nil
			a.coalesceFlushing = false
			a.coalesceInjecting = true
			a.mu.Unlock()
			break
		}
		ch := a.coalesceNotifyChanLocked()
		a.mu.Unlock()

		timer := time.NewTimer(rem)
		select {
		case <-ctx.Done():
			timer.Stop()
			a.mu.Lock()
			a.coalesceFlushing = false
			a.broadcastCoalesceLocked()
			a.mu.Unlock()
			return ctx.Err()
		case <-ch:
			timer.Stop()
		case <-timer.C:
		}
	}
	defer func() {
		a.mu.Lock()
		a.coalesceInjecting = false
		a.broadcastCoalesceLocked()
		a.mu.Unlock()
	}()
	if len(batch) == 0 {
		return nil
	}
	return a.injectCoalescedFollowups(ctx, batch, gen)
}

func (a *HerdrAgent) injectCoalescedFollowups(ctx context.Context, batch []herdrCoalesceItem, gen int64) error {
	if len(batch) == 0 {
		return nil
	}
	var groups [][]herdrCoalesceItem
	for _, item := range batch {
		keyFrom := strings.TrimSpace(item.msg.FromID)
		keyRoom := strings.TrimSpace(item.msg.RoomID)
		if len(groups) > 0 {
			prev := groups[len(groups)-1][0].msg
			if strings.TrimSpace(prev.FromID) == keyFrom && strings.TrimSpace(prev.RoomID) == keyRoom {
				groups[len(groups)-1] = append(groups[len(groups)-1], item)
				continue
			}
		}
		groups = append(groups, []herdrCoalesceItem{item})
	}

	for _, grp := range groups {
		a.mu.Lock()
		stale := a.coalesceGen != gen
		a.mu.Unlock()
		if stale {
			a.mu.Lock()
			for _, it := range grp {
				for _, id := range messageIDs(it.msg) {
					delete(a.coalesceBuffered, id)
				}
			}
			a.mu.Unlock()
			return nil
		}

		textParts := make([]string, 0, len(grp))
		mergedFiles := []string{}
		for _, it := range grp {
			if t := strings.TrimSpace(it.cleanedText); t != "" {
				textParts = append(textParts, t)
			}
			if files := a.prepareAttachments(ctx, it.msg); len(files) > 0 {
				mergedFiles = append(mergedFiles, files...)
			}
		}

		baseMsg := grp[len(grp)-1].msg
		baseMsg.Text = strings.Join(textParts, "\n\n")
		prompt, marker := FormatHerdrPrompt(baseMsg, mergedFiles)

		sent, sendErr := a.sendWhenUnblocked(ctx, grp, prompt, func() bool {
			a.mu.Lock()
			defer a.mu.Unlock()
			return a.coalesceGen != gen
		})
		for _, it := range grp {
			if sent {
				a.markDelivered(ctx, it.msg)
			}
			a.mu.Lock()
			for _, id := range messageIDs(it.msg) {
				delete(a.coalesceBuffered, id)
			}
			if !sent {
				a.releaseHeldLocked(messageIDs(it.msg))
			}
			a.mu.Unlock()
		}
		if !sent {
			return sendErr
		}
		if sendErr != nil {
			_, _ = a.Hub.SendMessage(ctx, baseMsg.FromID, fmt.Sprintf("⚠️ [%s] 터미널(%s) 전송 실패: %s", a.effectiveAlias(), a.Terminal, describeHcError(sendErr)), AsyncReplyRoom(ctx, baseMsg.RoomID), baseMsg.ID, false, nil)
			continue
		}

		a.mu.Lock()
		if a.coalesceGen == gen {
			a.pendingFollowups = append(a.pendingFollowups, herdrFollowup{msg: baseMsg, prompt: prompt, marker: marker})
			a.broadcastCoalesceLocked()
		}
		a.mu.Unlock()

		if a.QueueAck {
			hasHuman := false
			for _, it := range grp {
				if isHerdrHumanMessage(it.msg) {
					hasHuman = true
					break
				}
			}
			if hasHuman {
				_, _ = a.Hub.SendMessage(ctx, baseMsg.FromID, fmt.Sprintf("📨 [%s] 현재 턴 진행 중이라 터미널(%s) 입력 대기열에 전달했습니다.", a.effectiveAlias(), a.Terminal), AsyncReplyRoom(ctx, baseMsg.RoomID), baseMsg.ID, false, nil)
			}
		}
	}
	return nil
}

func (a *HerdrAgent) popPendingFollowup(ctx context.Context, turnGen int64) (herdrFollowup, bool) {
	for {
		a.mu.Lock()
		if a.interruptGen != turnGen {
			a.mu.Unlock()
			return herdrFollowup{}, false
		}
		if !a.coalesceFlushing && !a.coalesceInjecting {
			if len(a.pendingFollowups) == 0 {
				a.mu.Unlock()
				return herdrFollowup{}, false
			}
			last := a.pendingFollowups[len(a.pendingFollowups)-1]
			a.pendingFollowups = nil
			a.mu.Unlock()
			return last, true
		}
		ch := a.coalesceNotifyChanLocked()
		a.mu.Unlock()

		select {
		case <-ctx.Done():
			return herdrFollowup{}, false
		case <-ch:
		}
	}
}

func (a *HerdrAgent) armPostTurnBackgroundWatch(fromID, fromKind, roomID string, replyToID int64, turnCursor any, promptMarker string, outcome herdrWaitOutcome, mySeq, turnGen int64) {
	if isHerdrPeerBotWatchBlocked(fromKind, roomID) {
		return
	}
	if outcome.silent {
		return
	}
	if a.DisableBgWatch || a.Transcripts == nil {
		return
	}
	if outcome.interrupted || outcome.localUserInput {
		return
	}
	provider := firstNonEmptyString(
		strings.TrimSpace(outcome.provider),
		HerdrTranscriptCursorCLI(outcome.nextCursor),
		HerdrTranscriptCursorCLI(turnCursor),
		a.resolvedCLI(),
	)
	if !isSupportedBgWatchProvider(provider) {
		return
	}
	pinnedPath := strings.TrimSpace(outcome.cursorPath)
	if pinnedPath == "" {
		pinnedPath = HerdrTranscriptCursorPath(outcome.nextCursor)
	}
	if pinnedPath == "" {
		pinnedPath = HerdrTranscriptCursorPath(turnCursor)
	}
	if pinnedPath == "" {
		return
	}

	var watchCursor any
	marker := ""
	lastRelayedEventID := ""
	switch {
	case outcome.cursorAdvanced:
		// The transcript-derived reply for the just-finished turn was already
		// delivered. Continue after it and deduplicate that event if the file is
		// reread while the transcript writer catches up.
		watchCursor = outcome.nextCursor
		lastRelayedEventID = strings.TrimSpace(outcome.finalEventID)
	case outcome.timedOutStillWorking,
		strings.TrimSpace(outcome.reply) == "" && outcome.waitErr == nil:
		// Either the timeout/still-working fallback or an empty settle fallback
		// (clean early `hc wait` or timeout before transcript flush) was sent
		// before any transcript reply was delivered. Keep the pre-turn cursor
		// and original prompt marker so the first real final reply can be
		// relayed once it flushes. If reprobe discovered a different file than
		// turnCursor, rebind onto pinnedPath at MarkerLineIdx instead of
		// carrying over the wrong file's LineCount.
		watchCursor = turnCursor
		if HerdrTranscriptCursorPath(turnCursor) != pinnedPath {
			watchCursor = rebindHerdrTranscriptCursorPath(a.Transcripts, turnCursor, pinnedPath, outcome.markerLineIdx, outcome.hasMarkerLine)
		}
		marker = strings.TrimSpace(promptMarker)
	default:
		// In particular, do not arm after a normal screen-scraped reply: there is
		// no transcript event boundary that would make a later relay duplicate-safe.
		return
	}
	if watchCursor == nil {
		return
	}
	watchCursor = pinHerdrTranscriptCursorPath(a.Transcripts, watchCursor, pinnedPath)

	var superseded *herdrBgWatch
	a.mu.Lock()
	if a.dispatchSeq != mySeq || a.interruptGen != turnGen {
		a.mu.Unlock()
		return
	}
	// The defer in dispatchLiveHC performs the same sequence-guarded cleanup for
	// error paths. Do it here before the armability check so the check observes
	// the post-turn idle state required by the relay contract.
	if a.dispatchSeq == mySeq {
		a.dispatching = false
		a.dispatchingLive = false
	}
	if a.dispatching && a.dispatchingLive {
		a.mu.Unlock()
		return
	}
	now := time.Now()
	ttl := a.bgWatchTTL()
	maxDur := a.bgWatchMaxDuration()
	if a.BgWatchMaxDuration <= 0 && maxDur < ttl {
		maxDur = ttl
	}
	maxExpiresAt := now.Add(maxDur)
	expiresAt := now.Add(ttl)
	if expiresAt.After(maxExpiresAt) {
		expiresAt = maxExpiresAt
	}
	// Only pin the peer to "working" when the turn has NOT produced a reply yet
	// (timeout/still-working fallback or empty-settle fallback). A normal
	// completed reply (cursorAdvanced) must leave the peer idle immediately.
	holdActive := !outcome.cursorAdvanced
	superseded = a.bgWatch
	a.bgWatch = &herdrBgWatch{
		fromID:             strings.TrimSpace(fromID),
		fromKind:           strings.TrimSpace(fromKind),
		roomID:             strings.TrimSpace(roomID),
		replyToID:          replyToID,
		cursor:             watchCursor,
		cursorPath:         pinnedPath,
		marker:             marker,
		turnGen:            turnGen,
		dispatchSeq:        mySeq,
		armedAt:            now,
		expiresAt:          expiresAt,
		maxExpiresAt:       maxExpiresAt,
		relaysLeft:         a.bgWatchMaxRelays(),
		lastRelayedEventID: lastRelayedEventID,
		holdingActivity:    holdActive,
	}
	a.mu.Unlock()

	if holdActive {
		a.holdBgWatchActivity(context.Background(), "백그라운드 후속 작업 진행 중", expiresAt)
	} else {
		// The reply for this turn was already delivered (or no turn is pending):
		// keep the watch armed passively so future background subagent wakes are
		// still detected and relayed, but let the peer show idle right away.
		a.releaseBgWatchActivity(context.Background())
		// A passive watch no longer suppresses idle updates (see
		// isHoldingBgWatchActivity), so clear any residual "working" left over
		// from this turn instead of leaving the peer stuck on the hub.
		// ActivityStreamer still owns its own active lease/refcount here, so this
		// direct idle report cannot race with Activity.Finish(): the streamer
		// emits its own idle transition once the lease ends.
		a.safeSetActivity(context.Background(), "idle", "", false)
	}

	if superseded != nil && (superseded.fromID != strings.TrimSpace(fromID) || superseded.roomID != strings.TrimSpace(roomID)) {
		a.log(fmt.Sprintf("[herdr:%s] superseded background follow-up watch for %s/%s while arming %s/%s", a.effectiveAlias(), superseded.fromID, superseded.roomID, fromID, roomID))
	}
}

func (a *HerdrAgent) restoreSupersededBackgroundWatch(superseded *herdrBgWatch, effectiveCWD string, outcome herdrWaitOutcome, mySeq, turnGen int64) {
	if superseded == nil || a.DisableBgWatch || a.Transcripts == nil {
		return
	}
	if isHerdrPeerBotWatchBlocked(superseded.fromKind, superseded.roomID) {
		return
	}
	if outcome.interrupted || outcome.localUserInput || outcome.timedOutStillWorking {
		return
	}
	if superseded.relaysLeft <= 0 || strings.TrimSpace(superseded.cursorPath) == "" {
		return
	}
	now := time.Now()
	if !now.Before(superseded.expiresAt) || (!superseded.maxExpiresAt.IsZero() && !now.Before(superseded.maxExpiresAt)) {
		return
	}

	pinnedPath := strings.TrimSpace(superseded.cursorPath)
	outPath := strings.TrimSpace(outcome.cursorPath)
	if outPath == "" {
		outPath = HerdrTranscriptCursorPath(outcome.nextCursor)
	}
	if outPath != "" && outPath != pinnedPath {
		return
	}

	var watchCursor any
	if outcome.cursorAdvanced && outcome.nextCursor != nil {
		watchCursor = outcome.nextCursor
	} else {
		cliHint := firstNonEmptyString(
			strings.TrimSpace(outcome.provider),
			HerdrTranscriptCursorCLI(outcome.nextCursor),
			HerdrTranscriptCursorCLI(superseded.cursor),
			a.resolvedCLI(),
		)
		if snapper, ok := a.Transcripts.(herdrTranscriptPathSnapper); ok {
			snap := snapper.SnapshotCursorForPath(cliHint, strings.TrimSpace(effectiveCWD), strings.TrimSpace(a.effectiveConversationID()), pinnedPath)
			if snap != nil {
				if snapPath := HerdrTranscriptCursorPath(snap); snapPath == "" || snapPath == pinnedPath {
					watchCursor = snap
				}
			}
		}
		if watchCursor == nil && outcome.nextCursor != nil {
			if curPath := HerdrTranscriptCursorPath(outcome.nextCursor); curPath == "" || curPath == pinnedPath {
				watchCursor = outcome.nextCursor
			}
		}
	}
	if watchCursor == nil {
		return
	}
	watchCursor = pinHerdrTranscriptCursorPath(a.Transcripts, watchCursor, pinnedPath)

	restored := *superseded
	restored.cursor = watchCursor
	restored.cursorPath = pinnedPath
	restored.marker = ""
	restored.turnGen = turnGen
	restored.dispatchSeq = mySeq
	restored.retryEventID = ""
	restored.retryCount = 0
	restored.holdingActivity = false
	if fid := strings.TrimSpace(outcome.finalEventID); fid != "" {
		restored.lastRelayedEventID = fid
	}

	a.mu.Lock()
	if a.dispatchSeq != mySeq || a.interruptGen != turnGen {
		a.mu.Unlock()
		return
	}
	if a.dispatchSeq == mySeq {
		a.dispatching = false
		a.dispatchingLive = false
	}
	if a.dispatching && a.dispatchingLive {
		a.mu.Unlock()
		return
	}
	a.bgWatch = &restored
	a.mu.Unlock()

	a.releaseBgWatchActivity(context.Background())
	a.safeSetActivity(context.Background(), "idle", "", false)
	a.log(fmt.Sprintf("[herdr:%s] restored human background follow-up watch for %s/%s after bot-peer dispatch", a.effectiveAlias(), restored.fromID, restored.roomID))
}

func (a *HerdrAgent) dispatchLiveHC(ctx context.Context, m hub.Message, t HcTerminal, prompt, marker string, forced bool) error {
	acquired := false
	if !(forced && a.isDispatchingLive()) {
		a.dispatchMu.Lock()
		acquired = true
	}

	// Every live dispatch — including a forced !! dispatch that deliberately
	// bypasses dispatchMu — gets a new sequence number and supersedes any armed
	// background watch before the prompt is sent to the terminal. Reconcile the
	// live CLI BEFORE capturing superseded so a CLI switch drops the previous
	// CLI's watch and it can never be resurrected by restoreSupersededBackgroundWatch.
	a.mu.Lock()
	var switchedLiveCLI, releaseLiveActivity bool
	if !a.dispatching {
		switchedLiveCLI, releaseLiveActivity = a.reconcileLiveCLILocked(t.Agent)
	}
	a.dispatchSeq++
	mySeq := a.dispatchSeq
	turnGen := a.interruptGen
	a.dispatching = true
	a.dispatchingLive = true
	superseded := a.bgWatch
	a.bgWatch = nil
	a.mu.Unlock()
	if switchedLiveCLI {
		a.log(fmt.Sprintf("[herdr:%s] reconciled live CLI to %s", a.effectiveAlias(), t.Agent))
	}
	if releaseLiveActivity {
		a.logBgWatchCleared("cli_switch")
		a.releaseBgWatchActivity(ctx)
	}
	senderLabel := firstNonEmptyString(strings.TrimSpace(m.FromAlias), strings.TrimSpace(m.FromID), "user")
	var activityLease *ActivityLease
	if a.Activity != nil {
		if pid := a.activityPeerID(); pid != "" {
			activityLease = a.Activity.Begin(ctx, pid, fmt.Sprintf("%s 요청 처리 중…", senderLabel))
		}
	}
	if superseded != nil {
		a.logBgWatchCleared("new_dispatch")
		a.releaseBgWatchActivity(ctx)
		if superseded.fromID != strings.TrimSpace(m.FromID) || superseded.roomID != strings.TrimSpace(m.RoomID) {
			a.log(fmt.Sprintf("[herdr:%s] superseded background follow-up watch for %s/%s with new dispatch for %s/%s", a.effectiveAlias(), superseded.fromID, superseded.roomID, m.FromID, m.RoomID))
		}
	}

	defer func() {
		a.mu.Lock()
		wasCurrent := a.dispatchSeq == mySeq
		if wasCurrent {
			a.dispatching = false
			a.dispatchingLive = false
		}
		a.mu.Unlock()
		if acquired {
			a.dispatchMu.Unlock()
		}
		if activityLease != nil {
			a.Activity.End(context.Background(), activityLease)
		} else if wasCurrent {
			a.safeSetActivity(ctx, "idle", "", true)
		}
	}()

	a.safeSetSummary(ctx, true)
	if activityLease == nil {
		a.safeSetActivity(ctx, "working", fmt.Sprintf("%s 요청 처리 중…", senderLabel), true)
	}

	effectiveCWD := strings.TrimSpace(t.Cwd)
	if effectiveCWD == "" {
		effectiveCWD = strings.TrimSpace(a.Cwd)
	}

	var txCursor any
	if a.Transcripts != nil {
		cliHint := a.effectiveCLI()
		// Unsupported live CLIs (devin/grok, etc.) must skip transcript discovery
		// completely and fall back to screen capture only.
		if cliHint == "" || HerdrNormalizeCLIKind(cliHint) != "" {
			cid := strings.TrimSpace(a.effectiveConversationID())
			if cid == "" {
				if pref := a.confirmedTranscriptPathFor(cliHint); pref != "" {
					if snapper, ok := a.Transcripts.(herdrTranscriptPathSnapper); ok {
						txCursor = snapper.SnapshotCursorForPath(cliHint, effectiveCWD, "", pref)
					}
				}
			}
			if txCursor == nil && (cliHint != "" || effectiveCWD != "" || cid != "") {
				txCursor = a.Transcripts.SnapshotCursor(cliHint, effectiveCWD, cid)
			}
		}
	}

	targetAddr := firstNonEmptyString(strings.TrimSpace(t.Address), strings.TrimSpace(a.Terminal))
	before, _ := a.Runner.Read(ctx, targetAddr, 300)
	if err := a.Runner.Send(ctx, targetAddr, prompt); err != nil {
		if isHcBlockedError(err) {
			// A dialog opened between the status check and the send. Nothing was
			// typed, so give back what this dispatch took over and hold m.
			a.mu.Lock()
			restored := superseded != nil && a.bgWatch == nil && a.dispatchSeq == mySeq && a.interruptGen == turnGen
			var holdUntil time.Time
			if restored {
				superseded.dispatchSeq = mySeq
				a.bgWatch = superseded
				if superseded.holdingActivity {
					holdUntil = superseded.expiresAt
				}
			}
			a.mu.Unlock()
			if !holdUntil.IsZero() {
				a.holdBgWatchActivity(ctx, "백그라운드 후속 작업 진행 중", holdUntil)
			}
			a.noteBlocked()
			return ErrMessageDeferred
		}
		a.markDelivered(ctx, m)
		_, _ = a.Hub.SendMessage(ctx, m.FromID, fmt.Sprintf("⚠️ [%s] 터미널(%s) 전송 실패: %s", a.effectiveAlias(), targetAddr, describeHcError(err)), AsyncReplyRoom(ctx, m.RoomID), m.ID, false, nil)
		return nil
	}
	// Mark delivered immediately after prompt injection before long wait.
	a.markDelivered(ctx, m)

	outcome, err := a.waitForLiveReply(ctx, targetAddr, before, prompt, marker, turnGen, txCursor)
	if err != nil {
		return err
	}
	if outcome.interrupted {
		return nil
	}
	if !outcome.turnStarted {
		a.clearConfirmedTranscript()
	}
	reply, silent := herdrStripAndDetectSilentReply(outcome.reply, a.recentReplySnapshot()...)
	silent = silent || outcome.silent
	outcome.silent = silent
	isFallback := false
	if !silent && strings.TrimSpace(reply) == "" {
		if fb := a.formatOutcomeFallbackForSender(ctx, targetAddr, outcome, m); fb != "" {
			reply = fb
			isFallback = true
		}
	}
	if !silent && strings.TrimSpace(reply) != "" {
		reply = FormatChatFriendlyReply(reply)
		replyRoom := AsyncReplyRoom(ctx, m.RoomID)
		if _, err := a.Hub.SendMessage(ctx, m.FromID, reply, replyRoom, m.ID, false, nil); err != nil {
			return err
		}
		if !isFallback {
			a.rememberReply(reply)
		}
	}

	initialFromID := strings.TrimSpace(m.FromID)
	initialFromKind := herdrMessageWatchFromKind(m)
	initialRoomID := strings.TrimSpace(AsyncReplyRoom(ctx, m.RoomID))

	var humanWatchFromID string
	var humanWatchFromKind string
	var humanWatchRoomID string
	var humanWatchReplyToID int64
	hasHumanMsg := false
	humanWatchSilent := false
	lastTurnWasBot := isHerdrPeerBotWatchBlocked(initialFromKind, initialRoomID)
	if !lastTurnWasBot {
		humanWatchFromID = initialFromID
		humanWatchFromKind = initialFromKind
		humanWatchRoomID = initialRoomID
		humanWatchReplyToID = m.ID
		hasHumanMsg = true
		humanWatchSilent = outcome.silent
	}

	lastPromptMarker := a.buildTranscriptNeedle(marker, prompt)
	lastTurnCursor := txCursor
	lastOutcome := outcome

	currentScreen := outcome.lastScreen
	currentCursor := outcome.nextCursor
	for i := 0; i < herdrMaxFollowupTurns; i++ {
		fu, ok := a.popPendingFollowup(ctx, turnGen)
		if !ok {
			break
		}
		fuSender := firstNonEmptyString(strings.TrimSpace(fu.msg.FromAlias), strings.TrimSpace(fu.msg.FromID), senderLabel)
		a.safeSetActivity(ctx, "working", fmt.Sprintf("%s 후속 요청 처리 중…", fuSender), true)
		turnCursor := currentCursor
		fuOut, fuErr := a.waitForLiveReply(ctx, targetAddr, currentScreen, fu.prompt, fu.marker, turnGen, currentCursor)
		if fuErr != nil {
			return fuErr
		}
		if fuOut.interrupted {
			return nil
		}
		if !fuOut.turnStarted {
			a.clearConfirmedTranscript()
		}
		fuReply, fuSilent := herdrStripAndDetectSilentReply(fuOut.reply, a.recentReplySnapshot()...)
		fuSilent = fuSilent || fuOut.silent
		fuOut.silent = fuSilent
		fuFallback := false
		if !fuSilent && strings.TrimSpace(fuReply) == "" {
			if fb := a.formatOutcomeFallbackForSender(ctx, targetAddr, fuOut, fu.msg); fb != "" {
				fuReply = fb
				fuFallback = true
			}
		}
		if !fuSilent && strings.TrimSpace(fuReply) != "" {
			fuReply = FormatChatFriendlyReply(fuReply)
			if _, err := a.Hub.SendMessage(ctx, fu.msg.FromID, fuReply, AsyncReplyRoom(ctx, fu.msg.RoomID), fu.msg.ID, false, nil); err != nil {
				return err
			}
			if !fuFallback {
				a.rememberReply(fuReply)
			}
		}
		fuFromID := strings.TrimSpace(fu.msg.FromID)
		fuFromKind := herdrMessageWatchFromKind(fu.msg)
		fuRoomID := strings.TrimSpace(AsyncReplyRoom(ctx, fu.msg.RoomID))
		if !isHerdrPeerBotWatchBlocked(fuFromKind, fuRoomID) {
			humanWatchFromID = fuFromID
			humanWatchFromKind = fuFromKind
			humanWatchRoomID = fuRoomID
			humanWatchReplyToID = fu.msg.ID
			hasHumanMsg = true
			humanWatchSilent = fuOut.silent
			lastTurnWasBot = false
		} else {
			lastTurnWasBot = true
		}
		lastPromptMarker = a.buildTranscriptNeedle(fu.marker, fu.prompt)
		lastTurnCursor = turnCursor
		lastOutcome = fuOut
		currentScreen = fuOut.lastScreen
		currentCursor = fuOut.nextCursor
	}

	if hasHumanMsg {
		armOutcome := lastOutcome
		armTurnCursor := lastTurnCursor
		armPromptMarker := lastPromptMarker
		if lastTurnWasBot {
			if humanWatchSilent || armOutcome.localUserInput || armOutcome.interrupted || armOutcome.timedOutStillWorking {
				return nil
			}
			armOutcome.silent = false
			armPromptMarker = ""
			if !armOutcome.cursorAdvanced {
				pinnedPath := strings.TrimSpace(armOutcome.cursorPath)
				if pinnedPath == "" {
					pinnedPath = HerdrTranscriptCursorPath(armOutcome.nextCursor)
				}
				if pinnedPath == "" {
					pinnedPath = HerdrTranscriptCursorPath(armTurnCursor)
				}
				if pinnedPath != "" && a.Transcripts != nil {
					cliHint := firstNonEmptyString(
						strings.TrimSpace(armOutcome.provider),
						HerdrTranscriptCursorCLI(armOutcome.nextCursor),
						HerdrTranscriptCursorCLI(armTurnCursor),
						a.resolvedCLI(),
					)
					if snapper, ok := a.Transcripts.(herdrTranscriptPathSnapper); ok {
						if snap := snapper.SnapshotCursorForPath(cliHint, effectiveCWD, strings.TrimSpace(a.effectiveConversationID()), pinnedPath); snap != nil {
							if snapPath := HerdrTranscriptCursorPath(snap); snapPath == "" || snapPath == pinnedPath {
								armOutcome.nextCursor = snap
								armOutcome.cursorPath = pinnedPath
								armOutcome.cursorAdvanced = true
							}
						}
					}
				}
				if !armOutcome.cursorAdvanced {
					return nil
				}
			}
		}
		a.armPostTurnBackgroundWatch(humanWatchFromID, humanWatchFromKind, humanWatchRoomID, humanWatchReplyToID, armTurnCursor, armPromptMarker, armOutcome, mySeq, turnGen)
	} else {
		a.restoreSupersededBackgroundWatch(superseded, effectiveCWD, lastOutcome, mySeq, turnGen)
	}
	return nil
}

func (a *HerdrAgent) dispatchClosedAgy(ctx context.Context, m hub.Message, prompt string) error {
	a.dispatchMu.Lock()
	a.mu.Lock()
	a.dispatchSeq++
	mySeq := a.dispatchSeq
	a.dispatching = true
	a.dispatchingLive = false
	hadWatch := a.bgWatch != nil
	a.bgWatch = nil
	a.mu.Unlock()
	senderLabel := firstNonEmptyString(strings.TrimSpace(m.FromAlias), strings.TrimSpace(m.FromID), "user")
	var activityLease *ActivityLease
	if a.Activity != nil {
		if pid := a.activityPeerID(); pid != "" {
			activityLease = a.Activity.Begin(ctx, pid, fmt.Sprintf("%s 요청 처리 중 (자동 재개)…", senderLabel))
		}
	}
	if hadWatch {
		a.logBgWatchCleared("new_dispatch")
		a.releaseBgWatchActivity(ctx)
	}
	defer func() {
		a.mu.Lock()
		wasCurrent := a.dispatchSeq == mySeq
		if wasCurrent {
			a.dispatching = false
			a.dispatchingLive = false
		}
		a.mu.Unlock()
		a.dispatchMu.Unlock()
		if activityLease != nil {
			a.Activity.End(context.Background(), activityLease)
		} else if wasCurrent {
			a.safeSetActivity(ctx, "idle", "", true)
		}
	}()

	a.safeSetSummary(ctx, false)
	if activityLease == nil {
		a.safeSetActivity(ctx, "working", fmt.Sprintf("%s 요청 처리 중 (자동 재개)…", senderLabel), true)
	}

	reply, runErr := a.AgyRunner.RunResume(ctx, a.Cwd, a.effectiveConversationID(), prompt)
	a.markDelivered(ctx, m)

	isFallback := false
	reply = strings.TrimSpace(reply)
	if _, silent := herdrStripAndDetectSilentReply(reply, a.recentReplySnapshot()...); silent {
		return nil
	}
	if runErr != nil && reply == "" {
		reply = fmt.Sprintf("⚠️ [%s] 자동 재개 실행 실패: %v", a.effectiveAlias(), runErr)
		isFallback = true
	} else if reply == "" {
		if isHerdrBotPeerMessage(m) {
			return nil
		}
		if a.directReplyAlreadySent(ctx, m) {
			return nil
		}
		reply = fmt.Sprintf("⚠️ [%s] 자동 재개 응답이 비어 있습니다.", a.effectiveAlias())
		isFallback = true
	}
	if _, err := a.Hub.SendMessage(ctx, m.FromID, reply, AsyncReplyRoom(ctx, m.RoomID), m.ID, false, nil); err != nil {
		return err
	}
	if !isFallback {
		a.rememberReply(reply)
	}
	return nil
}

// HandleMessages types each message into the terminal. It returns
// ErrMessageDeferred when a message was held because the terminal shows a
// dialog; that message is not marked delivered and has to be offered again.
func (a *HerdrAgent) HandleMessages(ctx context.Context, msgs []hub.Message) error {
	deferred := false
	for _, m := range msgs {
		fromID := strings.TrimSpace(m.FromID)
		if fromID == "" {
			continue
		}
		if a.Hub != nil && a.Hub.PeerID() != "" && fromID == a.Hub.PeerID() {
			continue
		}
		if a.isDeliveredOrBuffered(m) {
			continue
		}
		if ShouldSuppressHerdrInbound(m) {
			a.markDelivered(ctx, m)
			a.log(fmt.Sprintf("[herdr:%s] suppressed inbound bot loop message id=%d from=%s", a.effectiveAlias(), m.ID, fromID))
			continue
		}

		forced, cleanedText := StripForcePrefix(m.Text)
		t, findErr := a.Runner.Find(ctx, a.Terminal)
		live := findErr == nil && IsLiveTerminal(t)

		if live {
			if dialogOpen := IsBlockedTerminal(t); dialogOpen || a.isHeldBehindEarlier(m) {
				if dialogOpen {
					a.noteBlocked()
				}
				a.holdMessage(ctx, m, dialogOpen)
				deferred = true
				continue
			}

			policy := a.effectiveBusyPolicy()
			busyLive := a.isDispatchingLive()
			termWorking := IsBusyTerminal(t)

			if policy == "reject" && (termWorking || busyLive) && !forced {
				a.markDelivered(ctx, m)
				_, _ = a.Hub.SendMessage(ctx, m.FromID, formatHerdrBusyReply(a.effectiveAlias(), a.Terminal), m.RoomID, m.ID, false, nil)
				continue
			}
			if policy == "queue" && busyLive {
				if err := a.enqueueLiveFollowup(ctx, m, cleanedText); err != nil {
					return err
				}
				continue
			}

			localFiles := a.prepareAttachments(ctx, m)
			msgForPrompt := m
			if forced {
				msgForPrompt.Text = cleanedText
			}
			prompt, marker := FormatHerdrPrompt(msgForPrompt, localFiles)

			if a.QueueAck && policy == "queue" && termWorking && isHerdrHumanMessage(m) {
				_, _ = a.Hub.SendMessage(ctx, m.FromID, fmt.Sprintf("📨 [%s] 메인 세션 작업 중이라 터미널(%s) 입력 대기열에 전달했습니다. 현재 턴이 끝나면 이어서 답변할게요.", a.effectiveAlias(), a.Terminal), m.RoomID, m.ID, false, nil)
			}

			if err := a.dispatchLiveHC(ctx, m, t, prompt, marker, forced); errors.Is(err, ErrMessageDeferred) {
				a.holdMessage(ctx, m, true)
				deferred = true
			} else if err != nil {
				return err
			}
			continue
		}

		if a.canUseAgyFallback() {
			localFiles := a.prepareAttachments(ctx, m)
			msgForPrompt := m
			if forced {
				msgForPrompt.Text = cleanedText
			}
			prompt, _ := FormatHerdrPrompt(msgForPrompt, localFiles)
			if err := a.dispatchClosedAgy(ctx, m, prompt); err != nil {
				return err
			}
			continue
		}

		a.markDelivered(ctx, m)
		_, _ = a.Hub.SendMessage(ctx, m.FromID, "터미널을 찾지 못했습니다.", m.RoomID, m.ID, false, nil)
	}
	if deferred {
		return ErrMessageDeferred
	}
	return nil
}

// HerdrHostSessionConfig configures one session managed by RunHerdrHost.
type HerdrHostSessionConfig struct {
	Alias          string `json:"alias"`
	Terminal       string `json:"terminal"`
	Summary        string `json:"summary"`
	CLI            string `json:"cli,omitempty"`
	Cwd            string `json:"cwd,omitempty"`
	ConversationID string `json:"conversation_id,omitempty"`
	PeerID         string `json:"peer_id,omitempty"`
}

// HerdrHostConfig is the top-level JSON schema loaded by LoadHerdrHostConfig.
type HerdrHostConfig struct {
	HostName    string                   `json:"host_name"`
	HostSummary string                   `json:"host_summary"`
	Sessions    []HerdrHostSessionConfig `json:"sessions"`
}

func parseHerdrSessionEntry(raw json.RawMessage, idx int) (HerdrHostSessionConfig, error) {
	var asString string
	if json.Unmarshal(raw, &asString) == nil {
		asString = strings.TrimSpace(asString)
		if asString == "" {
			return HerdrHostSessionConfig{}, fmt.Errorf("sessions[%d] is empty", idx)
		}
		return HerdrHostSessionConfig{Alias: asString, Terminal: asString}, nil
	}
	var wire struct {
		Alias          string `json:"alias"`
		Terminal       string `json:"terminal"`
		Summary        string `json:"summary"`
		CLI            string `json:"cli"`
		Agent          string `json:"agent"`
		Cwd            string `json:"cwd"`
		ConversationID string `json:"conversation_id"`
		PeerID         string `json:"peer_id"`
	}
	if err := json.Unmarshal(raw, &wire); err != nil {
		return HerdrHostSessionConfig{}, fmt.Errorf("sessions[%d]: %w", idx, err)
	}
	obj := HerdrHostSessionConfig{
		Alias:          strings.TrimSpace(wire.Alias),
		Terminal:       strings.TrimSpace(wire.Terminal),
		Summary:        strings.TrimSpace(wire.Summary),
		CLI:            firstNonEmptyString(strings.TrimSpace(wire.CLI), strings.TrimSpace(wire.Agent)),
		Cwd:            strings.TrimSpace(wire.Cwd),
		ConversationID: strings.TrimSpace(wire.ConversationID),
		PeerID:         strings.TrimSpace(wire.PeerID),
	}
	if obj.Alias == "" {
		obj.Alias = obj.Terminal
	}
	if obj.Terminal == "" {
		obj.Terminal = obj.Alias
	}
	if obj.Alias == "" || obj.Terminal == "" {
		return HerdrHostSessionConfig{}, fmt.Errorf("sessions[%d] requires alias/terminal", idx)
	}
	return obj, nil
}

func LoadHerdrHostConfig(path string) (*HerdrHostConfig, error) {
	b, err := os.ReadFile(config.ExpandPath(path))
	if err != nil {
		return nil, err
	}
	var wire struct {
		HostName    string            `json:"host_name"`
		HostSummary string            `json:"host_summary"`
		Sessions    []json.RawMessage `json:"sessions"`
		Agents      []json.RawMessage `json:"agents"`
	}
	if err := json.Unmarshal(b, &wire); err != nil {
		var arr []json.RawMessage
		if err2 := json.Unmarshal(b, &arr); err2 != nil {
			return nil, err
		}
		wire.Sessions = arr
	}
	if len(wire.Sessions) == 0 {
		wire.Sessions = wire.Agents
	}
	cfg := &HerdrHostConfig{
		HostName:    strings.TrimSpace(wire.HostName),
		HostSummary: strings.TrimSpace(wire.HostSummary),
	}
	for i, raw := range wire.Sessions {
		sess, err := parseHerdrSessionEntry(raw, i)
		if err != nil {
			return nil, err
		}
		cfg.Sessions = append(cfg.Sessions, sess)
	}
	if len(cfg.Sessions) == 0 {
		return nil, errors.New("herdr config must contain a non-empty sessions array")
	}
	if cfg.HostName == "" {
		cfg.HostName = "Herdr-Host"
	}
	return cfg, nil
}

func herdrSessionMatchKey(s HerdrHostSessionConfig) string {
	if term := strings.TrimSpace(s.Terminal); term != "" {
		return strings.ToLower(term)
	}
	return strings.ToLower(strings.TrimSpace(s.Alias))
}

func herdrRawEntriesContain(entries []json.RawMessage, sess HerdrHostSessionConfig) (bool, error) {
	wantKey := herdrSessionMatchKey(sess)
	for i, raw := range entries {
		existing, err := parseHerdrSessionEntry(raw, i)
		if err != nil {
			return false, err
		}
		if herdrSessionMatchKey(existing) == wantKey {
			return true, nil
		}
	}
	return false, nil
}

// upsertHerdrHostConfigSession atomically appends sess to a Herdr host config
// file if no entry with the same terminal (or fallback alias, case-insensitive)
// already exists. It preserves symlinks, all 3 LoadHerdrHostConfig JSON shapes
// (top-level array, object with "sessions", object with "agents"), and unknown
// top-level keys, and never overwrites an unparseable file.
func upsertHerdrHostConfigSession(path string, sess HerdrHostSessionConfig) error {
	rawPath := strings.TrimSpace(path)
	if rawPath == "" {
		return errors.New("herdr config path is empty")
	}
	sess.Alias = strings.TrimSpace(sess.Alias)
	sess.Terminal = strings.TrimSpace(sess.Terminal)
	sess.Summary = strings.TrimSpace(sess.Summary)
	sess.CLI = strings.TrimSpace(sess.CLI)
	sess.Cwd = strings.TrimSpace(sess.Cwd)
	sess.ConversationID = strings.TrimSpace(sess.ConversationID)
	sess.PeerID = strings.TrimSpace(sess.PeerID)
	if sess.Alias == "" {
		sess.Alias = sess.Terminal
	}
	if sess.Terminal == "" {
		sess.Terminal = sess.Alias
	}
	if sess.Terminal == "" {
		return errors.New("herdr session requires terminal or alias")
	}

	targetPath := config.ExpandPath(rawPath)
	if resolved, err := filepath.EvalSymlinks(targetPath); err == nil {
		targetPath = resolved
	} else if !errors.Is(err, os.ErrNotExist) {
		return fmt.Errorf("resolve herdr config path: %w", err)
	} else if fi, lerr := os.Lstat(targetPath); lerr == nil && fi.Mode()&os.ModeSymlink != 0 {
		if linkTarget, rerr := os.Readlink(targetPath); rerr == nil {
			if !filepath.IsAbs(linkTarget) {
				linkTarget = filepath.Join(filepath.Dir(targetPath), linkTarget)
			}
			targetPath = linkTarget
		}
	}

	var outBytes []byte
	data, readErr := os.ReadFile(targetPath)
	if readErr != nil {
		if !errors.Is(readErr, os.ErrNotExist) {
			return fmt.Errorf("read herdr config: %w", readErr)
		}
		if err := config.SecureDir(filepath.Dir(targetPath)); err != nil {
			return fmt.Errorf("create herdr config dir: %w", err)
		}
		doc := struct {
			Sessions []HerdrHostSessionConfig `json:"sessions"`
		}{
			Sessions: []HerdrHostSessionConfig{sess},
		}
		var merr error
		outBytes, merr = json.MarshalIndent(doc, "", "  ")
		if merr != nil {
			return merr
		}
	} else {
		trimmed := bytes.TrimSpace(data)
		if len(trimmed) == 0 {
			return errors.New("parse herdr config: file is empty")
		}
		rawSess, merr := json.Marshal(sess)
		if merr != nil {
			return merr
		}
		switch trimmed[0] {
		case '[':
			var arr []json.RawMessage
			if err := json.Unmarshal(trimmed, &arr); err != nil {
				return fmt.Errorf("parse herdr config array: %w", err)
			}
			dup, err := herdrRawEntriesContain(arr, sess)
			if err != nil {
				return fmt.Errorf("parse herdr config array entries: %w", err)
			}
			if dup {
				return nil
			}
			arr = append(arr, json.RawMessage(rawSess))
			outBytes, merr = json.MarshalIndent(arr, "", "  ")
			if merr != nil {
				return merr
			}
		case '{':
			var obj map[string]json.RawMessage
			if err := json.Unmarshal(trimmed, &obj); err != nil {
				return fmt.Errorf("parse herdr config object: %w", err)
			}
			var sessionsArr []json.RawMessage
			hasSessions := false
			if rawSessions, ok := obj["sessions"]; ok {
				hasSessions = true
				if bytes.Equal(bytes.TrimSpace(rawSessions), []byte("null")) {
					return errors.New(`parse herdr config: "sessions" must be a JSON array`)
				}
				if err := json.Unmarshal(rawSessions, &sessionsArr); err != nil {
					return fmt.Errorf(`parse herdr config "sessions": %w`, err)
				}
			}
			var agentsArr []json.RawMessage
			hasAgents := false
			if rawAgents, ok := obj["agents"]; ok {
				hasAgents = true
				if bytes.Equal(bytes.TrimSpace(rawAgents), []byte("null")) {
					return errors.New(`parse herdr config: "agents" must be a JSON array`)
				}
				if err := json.Unmarshal(rawAgents, &agentsArr); err != nil {
					return fmt.Errorf(`parse herdr config "agents": %w`, err)
				}
			}
			targetKey := "sessions"
			var targetList []json.RawMessage
			switch {
			case hasSessions && len(sessionsArr) > 0:
				targetKey = "sessions"
				targetList = sessionsArr
			case hasAgents && len(agentsArr) > 0:
				targetKey = "agents"
				targetList = agentsArr
			default:
				targetKey = "sessions"
				targetList = sessionsArr
			}
			dup, err := herdrRawEntriesContain(targetList, sess)
			if err != nil {
				return fmt.Errorf("parse herdr config %q entries: %w", targetKey, err)
			}
			if dup {
				return nil
			}
			targetList = append(targetList, json.RawMessage(rawSess))
			encodedList, err := json.Marshal(targetList)
			if err != nil {
				return err
			}
			obj[targetKey] = json.RawMessage(encodedList)
			outBytes, merr = json.MarshalIndent(obj, "", "  ")
			if merr != nil {
				return merr
			}
		default:
			return errors.New("parse herdr config: top-level JSON must be an object or array")
		}
	}

	outBytes = append(outBytes, '\n')
	dir := filepath.Dir(targetPath)
	tmp, err := os.CreateTemp(dir, ".herdr-sessions-*.tmp")
	if err != nil {
		return err
	}
	tmpPath := tmp.Name()
	cleanup := true
	defer func() {
		if cleanup {
			_ = os.Remove(tmpPath)
		}
	}()
	if err := tmp.Chmod(0600); err != nil {
		_ = tmp.Close()
		return err
	}
	if _, err := tmp.Write(outBytes); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Sync(); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	if err := os.Rename(tmpPath, targetPath); err != nil {
		return err
	}
	cleanup = false
	return nil
}

// HerdrHostOptions holds optional production settings for RunHerdrHost.
type HerdrHostOptions struct {
	AgyRunner         AgyRunner
	BusyPolicy        string
	CoalesceSec       float64
	QueueAck          bool
	AttachmentsDir    string
	StatusSyncSec     time.Duration
	HostName          string
	HostSummary       string
	Transcripts       HerdrTranscriptTracker
	ReplyRefiner      func(before, after, promptMarker string) string
	ScreenActivityFn  func(string) bool
	LiveStatusFn      func(string) string
	Activity          *ActivityStreamer
	Logger            func(string)
	WakeCheckInterval time.Duration
	WakeJumpThreshold time.Duration
	WakeNowFn         func() time.Time
	WakeMonoFn        func() time.Duration
	OnWake            func(jump time.Duration)
	ConfigPath        string
}

// HerdrHostOption configures RunHerdrHost without breaking 8-arg callers.
type HerdrHostOption func(*HerdrHostOptions)

func WithHerdrAgyRunner(r AgyRunner) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.AgyRunner = r }
}

func WithHerdrBusyPolicy(policy string) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.BusyPolicy = strings.TrimSpace(policy) }
}

func WithHerdrCoalesceSec(sec float64) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.CoalesceSec = sec }
}

func WithHerdrQueueAck(enabled bool) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.QueueAck = enabled }
}

func WithHerdrAttachmentsDir(dir string) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.AttachmentsDir = strings.TrimSpace(dir) }
}

func WithHerdrStatusSyncInterval(d time.Duration) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.StatusSyncSec = d }
}

func WithHerdrHostIdentity(name, summary string) HerdrHostOption {
	return func(o *HerdrHostOptions) {
		if strings.TrimSpace(name) != "" {
			o.HostName = strings.TrimSpace(name)
		}
		if strings.TrimSpace(summary) != "" {
			o.HostSummary = strings.TrimSpace(summary)
		}
	}
}

func WithHerdrTranscripts(t HerdrTranscriptTracker) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.Transcripts = t }
}

func WithHerdrReplyRefiner(fn func(before, after, promptMarker string) string) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.ReplyRefiner = fn }
}

func WithHerdrScreenActivity(activityFn func(string) bool, liveStatusFn func(string) string) HerdrHostOption {
	return func(o *HerdrHostOptions) {
		o.ScreenActivityFn = activityFn
		o.LiveStatusFn = liveStatusFn
	}
}

func WithHerdrLogger(fn func(string)) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.Logger = fn }
}

func WithHerdrActivityStreamer(s *ActivityStreamer) HerdrHostOption {
	return func(o *HerdrHostOptions) { o.Activity = s }
}

func WithHerdrWakeWatch(checkInterval, jumpThreshold time.Duration, nowFn func() time.Time, monoFn func() time.Duration, onWake func(time.Duration)) HerdrHostOption {
	return func(o *HerdrHostOptions) {
		o.WakeCheckInterval = checkInterval
		o.WakeJumpThreshold = jumpThreshold
		o.WakeNowFn = nowFn
		o.WakeMonoFn = monoFn
		o.OnWake = onWake
	}
}

func WithHerdrConfigPath(path string) HerdrHostOption {
	return func(o *HerdrHostOptions) {
		o.ConfigPath = strings.TrimSpace(path)
	}
}

func herdrAgentIDForSession(sess HerdrHostSessionConfig, idx int) string {
	if term := strings.TrimSpace(sess.Terminal); term != "" {
		return term
	}
	return slug(sess.Alias, fmt.Sprintf("terminal-%d", idx+1))
}

func herdrBackoffWait(ctx context.Context, attempt int) bool {
	idx := attempt
	if idx < 0 {
		idx = 0
	}
	if idx >= len(herdrBackoffSchedule) {
		idx = len(herdrBackoffSchedule) - 1
	}
	t := time.NewTimer(herdrBackoffSchedule[idx])
	defer t.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-t.C:
		return true
	}
}

func reclaimOrRegisterHerdrHost(ctx context.Context, host *hub.Client, store *HerdrStateStore, hostName string, logFn func(string)) (string, error) {
	savedID := store.GetHostPeerID(hostName)
	if savedID != "" {
		if hb, err := host.Heartbeat(ctx, savedID, "", ""); err == nil && hb != nil && !hb.Reregister {
			_ = host.SavePeerID(savedID)
			_ = store.SetHostPeerID(hostName, savedID)
			return savedID, nil
		}
		// Seed saved ID into host subdir so Register passes peer_id and can adopt on 409.
		_ = host.SavePeerID(savedID)
	}
	for attempt := 0; ; attempt++ {
		if ctx.Err() != nil {
			return "", ctx.Err()
		}
		if savedID != "" && attempt > 0 {
			if hb, err := host.Heartbeat(ctx, savedID, "", ""); err == nil && hb != nil && !hb.Reregister {
				_ = host.SavePeerID(savedID)
				_ = store.SetHostPeerID(hostName, savedID)
				return savedID, nil
			}
		}
		id, err := host.Register(ctx)
		if err == nil && strings.TrimSpace(id) != "" {
			_ = store.SetHostPeerID(hostName, id)
			return id, nil
		}
		if logFn != nil && err != nil {
			logFn(fmt.Sprintf("[herdr-host:%s] register failed (%v); retrying", hostName, err))
		}
		if !herdrBackoffWait(ctx, attempt) {
			return "", ctx.Err()
		}
	}
}

func reclaimHerdrChildPeer(ctx context.Context, child *hub.Client, store *HerdrStateStore, sess HerdrHostSessionConfig, hostID, agentID, slugID string, existingPeers []hub.Peer) string {
	candidates := []string{}
	addCand := func(id string) {
		id = strings.TrimSpace(id)
		if id == "" {
			return
		}
		for _, c := range candidates {
			if c == id {
				return
			}
		}
		candidates = append(candidates, id)
	}

	// (a) ListPeers match on (host_id, agent_id) checking exact sess.Terminal and slug fallback.
	for _, p := range existingPeers {
		if strings.TrimSpace(p.HostID) != hostID || strings.TrimSpace(p.ID) == "" {
			continue
		}
		pa := strings.TrimSpace(p.AgentID)
		if pa == agentID || (slugID != "" && pa == slugID) {
			addCand(p.ID)
		}
	}
	// (b) Configured peer_id or saved sessions[alias].peer_id from HerdrStateStore.
	addCand(sess.PeerID)
	addCand(store.GetPeerID(sess.Alias))

	for _, cand := range candidates {
		if hb, err := child.Heartbeat(ctx, cand, "", ""); err == nil && hb != nil && !hb.Reregister {
			_ = child.SavePeerID(cand)
			_ = store.SetPeerID(sess.Alias, cand, sess.Terminal)
			return cand
		}
	}
	return ""
}

type herdrManagedChild struct {
	sess    HerdrHostSessionConfig
	agentID string
	slugID  string
	client  *hub.Client
	agent   *HerdrAgent
	daemon  *Daemon
}

func buildHerdrHostAgentSpecs(managed []*herdrManagedChild, terminals []HcTerminal) []hub.AgentSpec {
	specs := make([]hub.AgentSpec, 0, len(managed)+len(terminals))
	seen := make(map[string]struct{}, len(managed)*2+len(terminals))

	for _, ch := range managed {
		if ch == nil {
			continue
		}
		id := strings.TrimSpace(ch.agentID)
		if id == "" {
			continue
		}
		lowID := strings.ToLower(id)
		if _, dup := seen[lowID]; dup {
			continue
		}
		seen[lowID] = struct{}{}
		if s := strings.ToLower(strings.TrimSpace(ch.slugID)); s != "" {
			seen[s] = struct{}{}
		}
		if term := strings.ToLower(strings.TrimSpace(ch.sess.Terminal)); term != "" {
			seen[term] = struct{}{}
		}
		name := strings.TrimSpace(ch.sess.Alias)
		if name == "" {
			name = id
		}
		specs = append(specs, hub.AgentSpec{ID: id, Name: name})
		if len(specs) >= herdrMaxHostAgentSpecs {
			return specs
		}
	}

	for _, t := range terminals {
		if !IsDiscoverableHerdrTerminal(t) {
			continue
		}
		addr := strings.TrimSpace(t.Address)
		lowAddr := strings.ToLower(addr)
		if _, dup := seen[lowAddr]; dup {
			continue
		}
		seen[lowAddr] = struct{}{}
		specs = append(specs, hub.AgentSpec{
			ID:   textutil.TruncateRunes(addr, herdrMaxAgentFieldLength),
			Name: discoverHerdrAgentName(t),
		})
		if len(specs) >= herdrMaxHostAgentSpecs {
			break
		}
	}

	return specs
}

func resolveUniqueHerdrAlias(preferred string, term HcTerminal, agentID string, managed []*herdrManagedChild) string {
	used := make(map[string]struct{}, len(managed))
	for _, ch := range managed {
		if ch == nil {
			continue
		}
		if al := strings.ToLower(strings.TrimSpace(ch.sess.Alias)); al != "" {
			used[al] = struct{}{}
		}
	}
	isTaken := func(cand string) bool {
		_, ok := used[strings.ToLower(strings.TrimSpace(cand))]
		return ok
	}

	aid := strings.TrimSpace(agentID)
	cand := strings.TrimSpace(preferred)
	if cand == "" || isTaken(cand) {
		cand = strings.TrimSpace(discoverHerdrAgentName(term))
	}
	if cand == "" {
		cand = aid
	}
	if !isTaken(cand) {
		return cand
	}

	base := cand
	if aid != "" && !strings.Contains(strings.ToLower(base), strings.ToLower(aid)) {
		next := fmt.Sprintf("%s (%s)", base, aid)
		if !isTaken(next) {
			return next
		}
	}
	for n := 2; ; n++ {
		next := fmt.Sprintf("%s (%s-%d)", base, aid, n)
		if !isTaken(next) {
			return next
		}
	}
}

func buildHerdrManagedChild(
	base *hub.Client,
	herdrStateDir string,
	hostID string,
	sess HerdrHostSessionConfig,
	agentID string,
	slugID string,
	live bool,
	runner HcRunnerInterface,
	replyWait, poll, hb time.Duration,
	hooks HostHooks,
	o HerdrHostOptions,
) *herdrManagedChild {
	child := base.Clone()
	child.Name = sess.Alias
	child.Kind = "openbot"
	child.Role = ""
	child.HostID = hostID
	child.AgentID = agentID
	child.PID = 0
	child.Summary = EffectiveHerdrSummary(sess.Summary, sess.Terminal, live)
	child.StateDir = filepath.Join(herdrStateDir, "children", agentID)

	ag := &HerdrAgent{
		Hub:              child,
		Runner:           runner,
		Terminal:         sess.Terminal,
		Alias:            sess.Alias,
		CLI:              sess.CLI,
		Cwd:              sess.Cwd,
		ConversationID:   sess.ConversationID,
		Summary:          sess.Summary,
		AgyRunner:        o.AgyRunner,
		BusyPolicy:       o.BusyPolicy,
		QueueAck:         o.QueueAck,
		CoalesceSec:      o.CoalesceSec,
		AttachmentsDir:   o.AttachmentsDir,
		ReplyWait:        replyWait,
		Transcripts:      o.Transcripts,
		ReplyRefiner:     o.ReplyRefiner,
		ScreenActivityFn: o.ScreenActivityFn,
		LiveStatusFn:     o.LiveStatusFn,
		Activity:         o.Activity,
		Logger:           o.Logger,
	}
	WireHerdrTranscriptDefaults(ag)
	var handler Handler = ag
	if hooks.WrapHandler != nil {
		handler = hooks.WrapHandler(child, handler, false)
	}
	d := NewDaemon(child, handler)
	d.SkipRegisterIfOnline = true
	d.SkipUnregisterOnExit = true
	if o.Logger != nil {
		d.Logger = o.Logger
	}
	if hooks.WireDaemon != nil {
		hooks.WireDaemon(child, d)
	}
	d.PollInterval = poll
	d.HeartbeatInterval = hb

	return &herdrManagedChild{
		sess:    sess,
		agentID: agentID,
		slugID:  slugID,
		client:  child,
		agent:   ag,
		daemon:  d,
	}
}

func syncHerdrSessionStatuses(ctx context.Context, runner HcRunnerInterface, store *HerdrStateStore, children []*herdrManagedChild) ([]HcTerminal, bool) {
	var terminals []HcTerminal
	hasList := false
	if lister, ok := runner.(HcLister); ok {
		if list, err := lister.List(ctx); err == nil {
			terminals = list
			hasList = true
		}
	}

	for _, ch := range children {
		if curID := ch.client.PeerID(); curID != "" && curID != store.GetPeerID(ch.sess.Alias) {
			_ = store.SetPeerID(ch.sess.Alias, curID, ch.sess.Terminal)
		}

		var entry HcTerminal
		var found bool
		if hasList {
			entry, found = findTerminalInSlice(terminals, ch.sess.Terminal)
		} else if runner != nil {
			if t, err := runner.Find(ctx, ch.sess.Terminal); err == nil {
				entry, found = t, true
			}
		}
		live := found && IsLiveTerminal(entry)
		working := found && IsBusyTerminal(entry)
		if found && live {
			ch.agent.mu.Lock()
			var switchedCLI, releaseCLIActivity bool
			if !ch.agent.dispatching {
				switchedCLI, releaseCLIActivity = ch.agent.reconcileLiveCLILocked(entry.Agent)
			}
			ch.agent.mu.Unlock()
			if switchedCLI {
				ch.agent.log(fmt.Sprintf("[herdr:%s] reconciled live CLI to %s", ch.agent.effectiveAlias(), entry.Agent))
			}
			if releaseCLIActivity {
				ch.agent.logBgWatchCleared("cli_switch")
				ch.agent.releaseBgWatchActivity(ctx)
			}
		}
		ch.agent.safeSetSummary(ctx, live)
		ch.agent.PollBackgroundFollowup(ctx)

		if live && IsBlockedTerminal(entry) {
			ch.agent.safeSetActivity(ctx, "working", ch.agent.blockedActivityDetail(), true)
			continue
		}

		if ch.agent.isDispatching() {
			continue
		}

		var childNames []string
		if hasList {
			for _, t := range terminals {
				if strings.EqualFold(strings.TrimSpace(t.Parent), strings.TrimSpace(ch.sess.Terminal)) && IsLiveTerminal(t) {
					name := firstNonEmptyString(strings.TrimSpace(t.Name), strings.TrimSpace(t.Address))
					if name != "" {
						childNames = append(childNames, name)
					}
				}
			}
		}

		formatPreview := func(names []string) string {
			if len(names) <= 2 {
				return strings.Join(names, ", ")
			}
			return fmt.Sprintf("%s 외 %d개", strings.Join(names[:2], ", "), len(names)-2)
		}

		if live && working {
			detail := fmt.Sprintf("터미널 %s 작업 중", ch.sess.Terminal)
			if len(childNames) > 0 {
				detail = fmt.Sprintf("%s · 하위 워커 %d개 (%s)", detail, len(childNames), formatPreview(childNames))
			}
			ch.agent.safeSetActivity(ctx, "working", detail, false)
		} else if live && len(childNames) > 0 {
			detail := fmt.Sprintf("하위 워커 %d개 실행 중 (%s) · 메인 입력 가능", len(childNames), formatPreview(childNames))
			ch.agent.safeSetActivity(ctx, "working", detail, false)
		} else {
			ch.agent.safeSetActivity(ctx, "idle", "", false)
		}
	}
	return terminals, hasList
}

// RunHerdrHost supervises the Herdr openbot-host group and one child Daemon
// per configured terminal session with Python-compatible state isolation,
// exact peer ID reclaim, WakeWatch recovery, bounded backoff retry, and
// periodic terminal status sync.
func RunHerdrHost(ctx context.Context, base *hub.Client, cfg *HerdrHostConfig, runner HcRunnerInterface, replyWait, poll, hb time.Duration, hooks HostHooks, opts ...HerdrHostOption) error {
	if cfg == nil || len(cfg.Sessions) == 0 {
		return errors.New("herdr host config is empty")
	}
	if base == nil || strings.TrimSpace(base.StateDir) == "" {
		return errors.New("state dir is required")
	}

	o := HerdrHostOptions{
		BusyPolicy:    "queue",
		StatusSyncSec: DefaultHerdrStatusSyncInterval,
	}
	for _, fn := range opts {
		if fn != nil {
			fn(&o)
		}
	}
	if o.BusyPolicy == "" {
		o.BusyPolicy = "queue"
	}
	if o.StatusSyncSec <= 0 {
		o.StatusSyncSec = DefaultHerdrStatusSyncInterval
	}
	if poll <= 0 {
		poll = 5 * time.Second
	}
	if hb <= 0 {
		hb = 30 * time.Second
	}

	if o.Activity == nil && hooks.Activity != nil {
		o.Activity = hooks.Activity
	}

	hostName := firstNonEmptyString(o.HostName, cfg.HostName, "Herdr-Host")
	hostSummary := firstNonEmptyString(o.HostSummary, cfg.HostSummary, base.Summary, fmt.Sprintf("Herdr 세션 호스트 (%d개 세션)", len(cfg.Sessions)))

	// CRITICAL Gate 1 safeguard: HerdrStateStore EXCLUSIVELY owns
	// `<herdrStateDir>/state.json`. Host and child hub clients live in
	// `host/` and `children/<agentID>/` subdirs so hub.Client.SavePeerID
	// NEVER clobbers `<herdrStateDir>/state.json`.
	herdrStateDir := config.ExpandPath(strings.TrimSpace(base.StateDir))
	store := NewHerdrStateStore(herdrStateDir)

	var termsMu sync.Mutex
	latestTerminals := map[string]HcTerminal{}
	var latestTerminalSlice []HcTerminal
	setLatestTerminals := func(list []HcTerminal) {
		nextMap := make(map[string]HcTerminal, len(list))
		nextSlice := make([]HcTerminal, len(list))
		copy(nextSlice, list)
		for _, t := range list {
			if addr := strings.ToLower(strings.TrimSpace(t.Address)); addr != "" {
				nextMap[addr] = t
			}
		}
		termsMu.Lock()
		latestTerminals = nextMap
		latestTerminalSlice = nextSlice
		termsMu.Unlock()
	}
	getLatestTerminal := func(agentID string) (HcTerminal, bool) {
		key := strings.ToLower(strings.TrimSpace(agentID))
		if key == "" {
			return HcTerminal{}, false
		}
		termsMu.Lock()
		t, ok := latestTerminals[key]
		termsMu.Unlock()
		return t, ok
	}
	snapshotTerminals := func() []HcTerminal {
		termsMu.Lock()
		defer termsMu.Unlock()
		out := make([]HcTerminal, len(latestTerminalSlice))
		copy(out, latestTerminalSlice)
		return out
	}

	var initialTerms []HcTerminal
	if lister, ok := runner.(HcLister); ok {
		if list, lerr := lister.List(ctx); lerr == nil {
			initialTerms = list
			setLatestTerminals(list)
		}
	}

	initialManaged := make([]*herdrManagedChild, 0, len(cfg.Sessions))
	for i, sess := range cfg.Sessions {
		agentID := herdrAgentIDForSession(sess, i)
		slugID := slug(sess.Terminal, fmt.Sprintf("terminal-%d", i+1))
		initialManaged = append(initialManaged, &herdrManagedChild{
			sess:    sess,
			agentID: agentID,
			slugID:  slugID,
		})
	}

	host := base.Clone()
	host.Name = hostName
	host.Kind = "openbot-host"
	host.Role = ""
	host.Summary = hostSummary
	host.SetAgents(buildHerdrHostAgentSpecs(initialManaged, initialTerms))
	host.PID = 0
	host.StateDir = filepath.Join(herdrStateDir, "host")

	hostID, err := reclaimOrRegisterHerdrHost(ctx, host, store, hostName, o.Logger)
	if err != nil {
		if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
			return nil
		}
		return fmt.Errorf("register herdr host: %w", err)
	}

	var hostMu sync.Mutex
	getHostID := func() string {
		hostMu.Lock()
		defer hostMu.Unlock()
		return hostID
	}
	setHostID := func(id string) {
		hostMu.Lock()
		hostID = id
		hostMu.Unlock()
	}

	existingPeers, _ := host.ListPeers(ctx)

	var childrenMu sync.Mutex
	children := make([]*herdrManagedChild, 0, len(cfg.Sessions))
	pendingAdopt := map[string]struct{}{}
	snapshotChildren := func() []*herdrManagedChild {
		childrenMu.Lock()
		defer childrenMu.Unlock()
		out := make([]*herdrManagedChild, len(children))
		copy(out, children)
		return out
	}

	for idx, sess := range cfg.Sessions {
		agentID := initialManaged[idx].agentID
		slugID := initialManaged[idx].slugID
		live := false
		if len(initialTerms) > 0 {
			if t, ok := findTerminalInSlice(initialTerms, sess.Terminal); ok {
				live = IsLiveTerminal(t)
			}
		} else if runner != nil {
			if t, err := runner.Find(ctx, sess.Terminal); err == nil {
				live = IsLiveTerminal(t)
			}
		}

		ch := buildHerdrManagedChild(
			base, herdrStateDir, getHostID(),
			sess, agentID, slugID, live,
			runner, replyWait, poll, hb, hooks, o,
		)

		// Reclaim existing child peer via ListPeers/store + Heartbeat before starting daemon.
		if reclaimedID := reclaimHerdrChildPeer(ctx, ch.client, store, sess, getHostID(), agentID, slugID, existingPeers); reclaimedID != "" {
			ch.agent.safeSetSummary(ctx, live)
		}

		children = append(children, ch)
	}

	runCtx, cancel := context.WithCancel(ctx)
	defer cancel()

	var wg sync.WaitGroup
	var configWriteMu sync.Mutex

	startChildSupervisor := func(ch *herdrManagedChild, allowEagerRegister bool) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for attempt := 0; ; attempt++ {
				if runCtx.Err() != nil {
					return
				}
				if allowEagerRegister {
					// Ensure newly registered child peer IDs are persisted immediately
					// into HerdrStateStore before entering the long-lived daemon loop.
					if attempt > 0 && ch.client.PeerID() == "" {
						if peers, lerr := host.ListPeers(runCtx); lerr == nil {
							reclaimHerdrChildPeer(runCtx, ch.client, store, ch.sess, getHostID(), ch.agentID, ch.slugID, peers)
						}
					}
					if ch.client.PeerID() == "" {
						ch.client.HostID = getHostID()
						if newID, rerr := ch.client.Register(runCtx); rerr == nil && strings.TrimSpace(newID) != "" {
							_ = store.SetPeerID(ch.sess.Alias, newID, ch.sess.Terminal)
						} else if rerr != nil {
							if o.Logger != nil && runCtx.Err() == nil {
								o.Logger(fmt.Sprintf("[herdr:%s] register failed (%v); retrying", ch.sess.Alias, rerr))
							}
							if !herdrBackoffWait(runCtx, attempt) {
								return
							}
							continue
						}
					}
				}

				err := ch.daemon.Run(runCtx)
				if curID := ch.client.PeerID(); curID != "" {
					_ = store.SetPeerID(ch.sess.Alias, curID, ch.sess.Terminal)
				}
				if runCtx.Err() != nil {
					return
				}
				if err != nil {
					if o.Logger != nil {
						o.Logger(fmt.Sprintf("[herdr:%s] daemon exited (%v); retrying", ch.sess.Alias, err))
					}
					if hub.IsHTTPStatus(err, 410) {
						return
					}
				}
				if !herdrBackoffWait(runCtx, attempt) {
					return
				}
			}
		}()
	}

	isDuplicateChildLocked := func(peerID, lowAgentID string) bool {
		for _, ch := range children {
			if ch == nil {
				continue
			}
			if ch.client != nil && strings.TrimSpace(ch.client.PeerID()) == peerID {
				return true
			}
			if strings.ToLower(strings.TrimSpace(ch.agentID)) == lowAgentID {
				return true
			}
			if strings.ToLower(strings.TrimSpace(ch.slugID)) == lowAgentID {
				return true
			}
		}
		return false
	}

	reconcileHerdrServedPeers := func(ctx context.Context, servedPeers []hub.ServedPeer) {
		seenPass := make(map[string]struct{}, len(servedPeers))
		for _, sp := range servedPeers {
			peerID := strings.TrimSpace(sp.ID)
			agentID := strings.TrimSpace(sp.AgentID)
			if peerID == "" || agentID == "" ||
				strings.Contains(agentID, "/") || strings.Contains(agentID, "\\") ||
				agentID == "." || agentID == ".." {
				continue
			}
			lowAgentID := strings.ToLower(agentID)
			if _, dup := seenPass[lowAgentID]; dup {
				continue
			}
			seenPass[lowAgentID] = struct{}{}

			func(sp hub.ServedPeer, peerID, agentID, lowAgentID string) {
				childrenMu.Lock()
				if ctx.Err() != nil || isDuplicateChildLocked(peerID, lowAgentID) {
					childrenMu.Unlock()
					return
				}
				if _, busy := pendingAdopt[lowAgentID]; busy {
					childrenMu.Unlock()
					return
				}
				pendingAdopt[lowAgentID] = struct{}{}
				childrenMu.Unlock()

				defer func() {
					childrenMu.Lock()
					delete(pendingAdopt, lowAgentID)
					childrenMu.Unlock()
				}()

				term, found := getLatestTerminal(agentID)
				if !found && runner != nil {
					if t, err := runner.Find(ctx, agentID); err == nil {
						term = t
						found = true
					}
				}
				if !found || !IsLiveTerminal(term) {
					return
				}
				termAddr := strings.TrimSpace(term.Address)
				if termAddr != "" && strings.Contains(termAddr, "/") {
					return
				}
				if termAddr == "" {
					term.Address = agentID
				}

				alias := resolveUniqueHerdrAlias(sp.Alias, term, agentID, snapshotChildren())
				sess := HerdrHostSessionConfig{
					Alias:    alias,
					Terminal: agentID,
					CLI:      herdrCLINameForAgent(term.Agent),
					Cwd:      strings.TrimSpace(term.Cwd),
				}
				slugID := slug(agentID, agentID)
				ch := buildHerdrManagedChild(
					base, herdrStateDir, getHostID(),
					sess, agentID, slugID, true,
					runner, replyWait, poll, hb, hooks, o,
				)
				if err := ch.client.SavePeerID(peerID); err != nil && o.Logger != nil {
					o.Logger(fmt.Sprintf("[herdr-host:%s] save dynamic peer_id for %s failed: %v", hostName, agentID, err))
				}
				if err := store.SetPeerID(alias, peerID, agentID); err != nil && o.Logger != nil {
					o.Logger(fmt.Sprintf("[herdr-host:%s] persist dynamic state for %s failed: %v", hostName, agentID, err))
				}

				childrenMu.Lock()
				if ctx.Err() != nil || isDuplicateChildLocked(peerID, lowAgentID) {
					childrenMu.Unlock()
					return
				}
				children = append(children, ch)
				startChildSupervisor(ch, false)
				childrenMu.Unlock()

				host.SetAgents(buildHerdrHostAgentSpecs(snapshotChildren(), snapshotTerminals()))

				if o.ConfigPath != "" {
					configWriteMu.Lock()
					perr := upsertHerdrHostConfigSession(o.ConfigPath, sess)
					configWriteMu.Unlock()
					if perr != nil && o.Logger != nil {
						o.Logger(fmt.Sprintf("[herdr-host:%s] persist adopted session %s to %s failed: %v", hostName, agentID, o.ConfigPath, perr))
					}
				}
			}(sp, peerID, agentID, lowAgentID)
		}
	}

	hostHeartbeatOnce := func() {
		curID := getHostID()
		resp, err := host.Heartbeat(runCtx, curID, "", "")
		needReregister := false
		if err != nil {
			if hub.IsHTTPStatus(err, 404) || hub.IsHTTPStatus(err, 410) {
				needReregister = true
			} else {
				if o.Logger != nil && runCtx.Err() == nil {
					o.Logger(fmt.Sprintf("[herdr-host:%s] heartbeat error: %v", hostName, err))
				}
				return
			}
		} else if resp != nil && resp.Reregister {
			needReregister = true
		}

		if needReregister {
			_ = host.ClearPeerID()
			if id, rerr := host.Register(runCtx); rerr == nil && strings.TrimSpace(id) != "" {
				setHostID(id)
				_ = store.SetHostPeerID(hostName, id)
			}
			return
		}
		if resp != nil && resp.UpdateRequested {
			if hooks.UpdateRequestWithClient != nil {
				hooks.UpdateRequestWithClient(host)
			} else if hooks.UpdateRequest != nil {
				hooks.UpdateRequest()
			}
		}
		if resp != nil && len(resp.ServedPeers) > 0 {
			reconcileHerdrServedPeers(runCtx, resp.ServedPeers)
		}
	}

	hostWakeCh := make(chan time.Duration, 1)
	ww := NewWakeWatch(o.WakeCheckInterval, o.WakeJumpThreshold, o.WakeNowFn, o.WakeMonoFn)
	wg.Add(1)
	go func() {
		defer wg.Done()
		ww.Run(runCtx, func(jump time.Duration) {
			if o.Logger != nil {
				o.Logger(fmt.Sprintf("[herdr-host:%s] %s", hostName, formatWakeLog(jump)))
			}
			select {
			case hostWakeCh <- jump:
			default:
			}
			for _, ch := range snapshotChildren() {
				ch.daemon.TriggerWake(jump)
			}
			if o.OnWake != nil {
				o.OnWake(jump)
			}
		})
	}()

	// Host heartbeat + periodic `hc ls` status sync loop.
	wg.Add(1)
	go func() {
		defer wg.Done()
		hbTicker := time.NewTicker(hb)
		syncTicker := time.NewTicker(o.StatusSyncSec)
		bgTicker := time.NewTicker(3 * time.Second)
		defer hbTicker.Stop()
		defer syncTicker.Stop()
		defer bgTicker.Stop()
		syncStatusesAndDiscovery := func() {
			if terms, ok := syncHerdrSessionStatuses(runCtx, runner, store, snapshotChildren()); ok {
				setLatestTerminals(terms)
				host.SetAgents(buildHerdrHostAgentSpecs(snapshotChildren(), terms))
			}
		}
		for {
			select {
			case <-runCtx.Done():
				return
			case <-hostWakeCh:
				hostHeartbeatOnce()
				syncStatusesAndDiscovery()
				hbTicker.Reset(hb)
				syncTicker.Reset(o.StatusSyncSec)
			case <-hbTicker.C:
				hostHeartbeatOnce()
			case <-syncTicker.C:
				syncStatusesAndDiscovery()
			case <-bgTicker.C:
				for _, ch := range snapshotChildren() {
					if ch.agent.HasBackgroundWatch() {
						ch.agent.PollBackgroundFollowup(runCtx)
					}
				}
			}
		}
	}()

	// Launch one resilient supervisor goroutine per initial child session with bounded backoff.
	for _, ch := range snapshotChildren() {
		startChildSupervisor(ch, true)
	}

	wg.Wait()
	for _, ch := range snapshotChildren() {
		if curID := ch.client.PeerID(); curID != "" && curID != store.GetPeerID(ch.sess.Alias) {
			_ = store.SetPeerID(ch.sess.Alias, curID, ch.sess.Terminal)
		}
	}
	return nil
}
