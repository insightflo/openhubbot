package transcripts

import (
	"strings"
	"testing"
)

func TestSanitizeLiveStatusDetail(t *testing.T) {
	tests := []struct {
		name string
		in   string
		want string
	}{
		{
			name: "empty",
			in:   "   ",
			want: "",
		},
		{
			name: "plain prose untouched",
			in:   "테스트 실행 중",
			want: "테스트 실행 중",
		},
		{
			name: "raw set -e bash dump",
			in:   "Running (set -e G1_FORK=1 dg wrap --brief-file .herdr/briefs/x.md)",
			want: "작업 실행 중",
		},
		{
			name: "env assignment command",
			in:   "G1_FORK=1 dg dispatch --brief-file brief.md",
			want: "작업 실행 중",
		},
		{
			name: "command substitution",
			in:   "preparing $(git rev-parse HEAD)",
			want: "작업 실행 중",
		},
		{
			name: "hc run command",
			in:   "hc run t4kw --timeout 30",
			want: "작업 실행 중",
		},
		{
			name: "hc wait command",
			in:   "hc wait t4kw --timeout 10",
			want: "작업 실행 중",
		},
		{
			name: "pipe chain",
			in:   "rg TODO | head -20",
			want: "작업 실행 중",
		},
		{
			name: "and chain",
			in:   "make build && make test",
			want: "작업 실행 중",
		},
		{
			name: "mixed raw line and safe line",
			in:   "set -e\n테스트 실행 중",
			want: "테스트 실행 중",
		},
		{
			name: "orchestrator dir marker",
			in:   ".herdr/briefs/response-herdr-async-go.md 읽는 중",
			want: "작업 실행 중",
		},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got := SanitizeLiveStatusDetail(tc.in)
			if got != tc.want {
				t.Fatalf("SanitizeLiveStatusDetail(%q) = %q, want %q", tc.in, got, tc.want)
			}
			for _, leaked := range []string{"set -e", "dg dispatch", "dg wrap", "--brief-file", ".herdr/", "hc run", "hc wait", "$("} {
				if strings.Contains(got, leaked) {
					t.Fatalf("sanitized detail leaked %q: %q", leaked, got)
				}
			}
		})
	}
}

func TestLooksLikeShellCommandLine(t *testing.T) {
	yes := []string{
		"● Running (set -e G1_FORK=1)",
		"FOO=bar ./run.sh",
		"echo $(date)",
		"dg dispatch --brief-file x.md",
		"dg wrap --brief-file .herdr/briefs/x.md",
		"hc run t4kw",
		"hc wait t4kw --timeout 10",
		"ls -la | grep go",
		"make build && make test",
		"$ git status",
		"#!/bin/bash",
		"bash -lc 'make test'",
		"sh -c 'echo hi'",
	}
	for _, line := range yes {
		if !looksLikeShellCommandLine(line) {
			t.Fatalf("expected shell command detection for %q", line)
		}
	}
	no := []string{
		"",
		"네, 말씀하세요! 대기하고 있습니다.",
		"● Running tests (pytest -q)",
		"● [12:00:00] deploy-watch running",
		"⡿  1/3 steps · Running tests",
		"All checks passed.",
		"작업 실행 중",
	}
	for _, line := range no {
		if looksLikeShellCommandLine(line) {
			t.Fatalf("did not expect shell command detection for %q", line)
		}
	}
}

func TestExtractHcLiveStatusSanitizesRawShellCommands(t *testing.T) {
	screen := "> [peers-bridge · CEO] 배포해줘\n\n● Running (set -e G1_FORK=1 dg wrap --brief-file .herdr/briefs/x.md)\n────────────────────\n>\n? for shortcuts\n"
	live := ExtractHcLiveStatus(screen)
	if live != "작업 실행 중" {
		t.Fatalf("live status = %q, want 작업 실행 중", live)
	}
	for _, leaked := range []string{"set -e", "dg wrap", "--brief-file", ".herdr/", "Running ("} {
		if strings.Contains(live, leaked) {
			t.Fatalf("live status leaked %q: %q", leaked, live)
		}
	}

	// Safe tool status still surfaces verbatim.
	safe := "> [peers-bridge · CEO] 테스트해줘\n\n● Running tests (pytest -q)\n"
	if got := ExtractHcLiveStatus(safe); !strings.Contains(got, "Running tests") {
		t.Fatalf("safe status = %q, want Running tests preserved", got)
	}
}

func TestScreenHasForegroundActivityIgnoresBashJobEcho(t *testing.T) {
	// A background dg/hc worker line must not mask a settled reply as activity.
	screen := "> [peers-bridge · CEO] 잠깐만.\n\n네, 말씀하세요! 대기하고 있습니다.\n● Running (set -e G1_FORK=1 dg wrap --brief-file .herdr/briefs/x.md)\n────────\n>\n? for shortcuts\n"
	if ScreenHasForegroundActivity(screen) {
		t.Fatal("bare bash job echo line must not report foreground activity")
	}

	// Historical bash echo lines are not activity either.
	historical := "> [peers-bridge · CEO] 확인\n\n완료했습니다.\n$ git status\nFOO=bar make test\n"
	if ScreenHasForegroundActivity(historical) {
		t.Fatal("historical shell echo lines must not report foreground activity")
	}

	// Real agent spinner/tool activity is still detected.
	active := "> [peers-bridge · CEO] 확인\n\n● Reading internal/connect/herdr.go\n"
	if !ScreenHasForegroundActivity(active) {
		t.Fatal("real foreground tool activity must still be detected")
	}
	spinner := "> [peers-bridge · CEO] 확인\n\n⠋ Working...\n"
	if !ScreenHasForegroundActivity(spinner) {
		t.Fatal("braille spinner must still be detected")
	}
}

const antigravityTipScreen = "\u28bf  Running command...\n" +
	"└ Tip: Use /diff to view uncommitted changes in your workspace.\n" +
	"───────────────────────────────────────────────────────────────────────\n" +
	">\n" +
	"───────────────────────────────────────────────────────────────────────\n" +
	"esc to cancel                              auto · Gemini 4 Neon · xhigh\n"

func TestAntigravityTipFooterChromeNeverLeaksAsReply(t *testing.T) {
	if got := StripTUIFooter(antigravityTipScreen); got != "" {
		t.Fatalf("StripTUIFooter leaked Antigravity tip chrome: %q", got)
	}
	if got := StripTUIChrome(antigravityTipScreen); got != "" {
		t.Fatalf("StripTUIChrome leaked Antigravity tip chrome: %q", got)
	}
	if got := ExtractRefinedHcReply("", antigravityTipScreen, ""); got != "" {
		t.Fatalf("ExtractRefinedHcReply leaked Antigravity tip chrome as a fake reply: %q", got)
	}
}

func TestRealReplyPreservedAboveTipFooter(t *testing.T) {
	before := "> [peers-bridge · CEO] 확인\n>\n? for shortcuts\n"
	after := "> [peers-bridge · CEO] 확인\n" +
		"네, 확인했습니다. 빌드가 통과했습니다.\n" +
		"└ Tip: Use /skills to browse available skills.\n" +
		"────────────────────────\n" +
		">\n" +
		"────────────────────────\n" +
		"esc to cancel                              auto · Gemini 4 Neon · xhigh\n"

	const want = "네, 확인했습니다. 빌드가 통과했습니다."
	if got := ExtractRefinedHcReply(before, after, "[peers-bridge · CEO]"); got != want {
		t.Fatalf("ExtractRefinedHcReply = %q, want %q", got, want)
	}
	if got := StripTUIChrome(after); !strings.Contains(got, want) || strings.Contains(got, "Tip:") {
		t.Fatalf("StripTUIChrome must keep the real reply and drop the tip, got %q", got)
	}
}

func TestTipChromeIgnoredByLiveStatusExtraction(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{in: "└ Tip: Use /diff to view uncommitted changes in your workspace.", want: "작업 실행 중"},
		{in: "진행 중\n└ Tip: Use /diff to view uncommitted changes in your workspace.", want: "진행 중"},
		{in: "작업 실행 중\n├ Hint: press ctrl+o to expand", want: "작업 실행 중"},
	}
	for _, tc := range cases {
		got := SanitizeLiveStatusDetail(tc.in)
		if got != tc.want {
			t.Fatalf("SanitizeLiveStatusDetail(%q) = %q, want %q", tc.in, got, tc.want)
		}
		if strings.Contains(got, "Tip:") || strings.Contains(got, "Hint:") {
			t.Fatalf("SanitizeLiveStatusDetail leaked tip chrome: %q", got)
		}
	}

	screen := "> [peers-bridge · CEO] 확인\n" +
		"● Reading internal/connect/refine.go\n" +
		"● Reading internal/connect/herdr.go\n" +
		"└ Tip: Use /diff to view uncommitted changes in your workspace.\n" +
		"────────\n" +
		">\n" +
		"────────\n" +
		"esc to cancel\n"
	live := ExtractHcLiveStatus(screen)
	if !strings.Contains(live, "Reading internal/connect/herdr.go") {
		t.Fatalf("ExtractHcLiveStatus = %q, want real activity status preserved", live)
	}
	if strings.Contains(live, "Tip:") {
		t.Fatalf("ExtractHcLiveStatus leaked tip chrome: %q", live)
	}
}

func TestNormalDirectoryTreeNotTreatedAsTipChrome(t *testing.T) {
	tree := "├─ cmd\n└─ internal"
	if got := StripTUIFooter(tree); got != tree {
		t.Fatalf("StripTUIFooter mangled a normal directory tree: %q", got)
	}
	if got := StripTUIChrome(tree); got != tree {
		t.Fatalf("StripTUIChrome mangled a normal directory tree: %q", got)
	}
	if tipChromeRe.MatchString("└─ internal") || tipChromeRe.MatchString("├─ cmd") {
		t.Fatal("tipChromeRe must not match plain box-drawing directory trees")
	}
}

const claudeNBSP = "\u00a0"

func claudeBottomBox(extraFooter ...string) string {
	box := "────────────────────────────────────────────────────────────────\n" +
		"❯" + claudeNBSP + "/\n" +
		"────────────────────────────────────────────────────────────────\n"
	footer := "  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt · ← 6 agents\n"
	if len(extraFooter) > 0 {
		footer = strings.Join(extraFooter, "\n") + "\n"
	}
	return box + footer
}

func TestClaudeCLINBSPFooterIncidentNeverLeaksAsReply(t *testing.T) {
	// Real t155 incident shape: NBSP input box, box-drawing rules, status emoji,
	// bypass-permissions footer with "esc to interrupt · ← 6 agents".
	before := "> [peers-bridge · CEO] 상태 확인\n\n" +
		"  이전 답변입니다.\n" +
		"────────────────────────────────────────────────────────────────\n" +
		"❯" + claudeNBSP + "/\n" +
		"────────────────────────────────────────────────────────────────\n" +
		"  🤖 Claude Opus\n" +
		"  🧠 high effort\n" +
		"  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt · ← 6 agents\n"
	after := "> [peers-bridge · CEO] 상태 확인\n\n" +
		"  이전 답변입니다.\n\n" +
		"  새 답변입니다.\n" +
		"────────────────────────────────────────────────────────────────\n" +
		"❯" + claudeNBSP + "/\n" +
		"────────────────────────────────────────────────────────────────\n" +
		"  🤖 Claude Opus\n" +
		"  🧠 high effort\n" +
		"  ⏵⏵ bypass permissions on (shift+tab to cycle) · esc to interrupt · ← 6 agents\n"

	got := ExtractRefinedHcReply(before, after, "[peers-bridge · CEO]")
	if got != "새 답변입니다." {
		t.Fatalf("ExtractRefinedHcReply = %q, want %q", got, "새 답변입니다.")
	}
	for _, leaked := range []string{
		"────────────────", "❯", "⏵⏵", "bypass permissions", "esc to interrupt",
		"← 6 agents", "🤖", "🧠",
	} {
		if strings.Contains(got, leaked) {
			t.Fatalf("reply leaked TUI footer %q: %q", leaked, got)
		}
	}

	// Only the footer/box present: nothing remains after bounded cut + chrome strip.
	onlyFooter := "✻ Churned for 3s\n" +
		"  ⎿  Tip: Use /status to inspect the current session.\n" +
		claudeBottomBox()
	if got := ExtractRefinedHcReply("", onlyFooter, ""); got != "" {
		t.Fatalf("footer-only screen leaked reply: %q", got)
	}

	// StripTUIFooter drops from the top rule through the end of the screen.
	if got := StripTUIFooter("본문입니다.\n" + claudeBottomBox()); got != "본문입니다." {
		t.Fatalf("StripTUIFooter = %q, want 본문입니다.", got)
	}

	// barePromptRe accepts NBSP, col0UserPromptRe stays ordinary-space only.
	if !barePromptRe.MatchString("❯" + claudeNBSP + " ") {
		t.Fatal("barePromptRe must accept NBSP prompt line")
	}
	if col0UserPromptRe.MatchString("❯" + claudeNBSP + "/") {
		t.Fatal("col0UserPromptRe must not match NBSP input-box line")
	}
}

func TestBottomInputBoxTruncationEdgeCases(t *testing.T) {
	// Non-empty typed input.
	typed := "본문입니다.\n" +
		"────────────────────────\n" +
		"❯ 빌드 로그 확인해줘\n" +
		"────────────────────────\n" +
		"  ⏵⏵ bypass permissions · ← 6 agents\n"
	if got := StripTUIFooter(typed); got != "본문입니다." {
		t.Fatalf("typed input box StripTUIFooter = %q", got)
	}

	// Multi-line wrapped input: only the first line starts with the prompt glyph.
	wrapped := "본문입니다.\n" +
		"────────────────────────\n" +
		"❯ 첫 줄 입력\n" +
		"  이어지는 두 번째 줄\n" +
		"  세 번째 줄\n" +
		"────────────────────────\n" +
		"  ⏵⏵ bypass permissions · ← 6 agents\n"
	if got := StripTUIFooter(wrapped); got != "본문입니다." {
		t.Fatalf("wrapped input box StripTUIFooter = %q", got)
	}

	// Labeled top rule.
	labeled := "본문입니다.\n" +
		"─── input ───\n" +
		"❯ /\n" +
		"────────────────────────\n" +
		"  ⏵⏵ bypass permissions · ← 6 agents\n"
	if got := StripTUIFooter(labeled); got != "본문입니다." {
		t.Fatalf("labeled top rule StripTUIFooter = %q", got)
	}

	// Markdown horizontal rules and blockquote must be preserved untouched.
	markdown := "본문입니다.\n---\n> 인용문입니다.\n---"
	if got := StripTUIFooter(markdown); got != markdown {
		t.Fatalf("markdown was truncated: %q", got)
	}
	if got := StripTUIChrome(markdown); got != markdown {
		t.Fatalf("StripTUIChrome mangled markdown: %q", got)
	}
}

func TestClaudeSpinnerAndSubOutputActivityDetection(t *testing.T) {
	// Intermediate prose + active multi-word spinner + ⎿ sub-output block.
	busy := "> [peers-bridge · CEO] 테스트해줘\n" +
		"먼저 코드를 확인하겠습니다.\n" +
		"✳ Running tests… (4s)\n" +
		"  ⎿  Tip: Use /status to inspect the current session.\n" +
		"    deeper-indented continuation line\n" +
		"  … +3 pending\n" +
		claudeBottomBox()
	if !ScreenHasForegroundActivity(busy) {
		t.Fatal("active Claude spinner with intermediate prose must be detected as foreground activity")
	}

	// A bare ⎿ tip/continuation block with no spinner must NOT be foreground activity.
	tipOnly := "> [peers-bridge · CEO] 테스트해줘\n" +
		"완료했습니다.\n" +
		"  ⎿  Tip: Use /status to inspect the current session.\n" +
		"    deeper-indented continuation line\n" +
		"  … +3 pending\n" +
		claudeBottomBox()
	if ScreenHasForegroundActivity(tipOnly) {
		t.Fatal("⎿ sub-output lines must never be flagged as foreground activity")
	}

	// Completed turn + ⎿ tip + footer is idle.
	done := "> [peers-bridge · CEO] 테스트해줘\n" +
		"완료했습니다.\n" +
		"✻ Baked for 14s\n" +
		"  ⎿  Tip: Use /status to inspect the current session.\n" +
		claudeBottomBox()
	if ScreenHasForegroundActivity(done) {
		t.Fatal("completed turn (timing summary + ⎿ tip + footer) must be idle")
	}
	if got := ExtractRefinedHcReply("", done, ""); got != "완료했습니다." {
		t.Fatalf("ExtractRefinedHcReply(completed) = %q, want 완료했습니다.", got)
	}
}
