package main

import (
	"context"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"unicode"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
	"github.com/insightflo/peers-bridge/internal/setup"
)

// nameUnnamedBot gives `peers connect --cli X` without a name one that says
// what it is and where it runs, like "claude-myapp-macbook". Without it every
// such bot was called "peers" and shared one state file. A machine that already
// has that shared state keeps it, so its bot stays the same bot.
func nameUnnamedBot(hc *hub.Client, cfg *config.Config, cli, cwd string) error {
	home, err := os.UserHomeDir()
	if hc == nil || err != nil || strings.TrimSpace(cfg.Name) != "" {
		return nil
	}
	shared := filepath.Join(home, ".peers-bridge", "client")
	if filepath.Clean(cfg.StateDir) != shared {
		return nil
	}
	host, _ := os.Hostname()
	name := defaultBotName(cli, cwd, home, host)
	resolved, err := config.Resolve(config.Options{EnvFile: cfg.EnvFile, BrokerURL: cfg.BrokerURL, BrokerAuth: cfg.BrokerAuth, Name: name, Summary: cfg.Summary})
	if err != nil {
		return err
	}
	// Commands without a name, like `peers send`, also write the shared file, so
	// a bot that already has its own state comes first.
	// With PEERS_STATE_DIR set to the shared folder both are the same file.
	own := filepath.Clean(resolved.StateDir) != shared && hasState(resolved.StateDir)
	if !own && hasState(shared) {
		return nil
	}
	if err := config.SecureDir(resolved.StateDir); err != nil {
		return err
	}
	cfg.Name, cfg.StateDir = name, resolved.StateDir
	hc.Name, hc.StateDir = name, resolved.StateDir
	return nil
}

func hasState(dir string) bool {
	_, err := os.Stat(filepath.Join(dir, "state.json"))
	return err == nil
}

func defaultBotName(cli, cwd, home, host string) string {
	folder := filepath.Base(cwd)
	if cwd == "" || filepath.Clean(cwd) == filepath.Clean(home) || folder == string(filepath.Separator) || folder == "." {
		folder = ""
	}
	host, _, _ = strings.Cut(host, ".")
	parts := []string{}
	for _, part := range []string{cli, folder, host} {
		if clean := namePart(part, 20); clean != "" {
			parts = append(parts, clean)
		}
	}
	if len(parts) == 0 {
		return "peers"
	}
	return strings.Join(parts, "-")
}

// namePart keeps letters and digits of any script, which hub names allow.
func namePart(s string, limit int) string {
	var out []rune
	for _, r := range strings.ToLower(strings.TrimSpace(s)) {
		if unicode.IsLetter(r) || unicode.IsDigit(r) {
			out = append(out, r)
		} else if len(out) > 0 && out[len(out)-1] != '-' {
			out = append(out, '-')
		}
	}
	if len(out) > limit {
		out = out[:limit]
	}
	return strings.Trim(string(out), "-")
}

func prefersKorean() bool {
	for _, key := range []string{"LC_ALL", "LC_MESSAGES", "LANG"} {
		if v := os.Getenv(key); v != "" {
			return strings.HasPrefix(strings.ToLower(v), "ko")
		}
	}
	return false
}

func printConnected(w io.Writer, name, id, url, cli string) {
	if prefersKorean() {
		fmt.Fprintf(w, "연결됐어요. 봇 이름: %s (%s) · 허브: %s · 답하는 프로그램: %s\n", name, id, url, cli)
		fmt.Fprintln(w, "이제 대시보드에서 이 봇에게 말을 걸 수 있어요. 이 창을 닫거나 Ctrl+C를 누르면 봇이 꺼져요.")
		return
	}
	fmt.Fprintf(w, "Connected as %s (%s) to %s, answering with %s.\n", name, id, url, cli)
	fmt.Fprintln(w, "You can now message this bot from the dashboard. Closing this window or pressing Ctrl+C stops it.")
}

// warnSignedOutCLI says so before the first message fails with a login error.
func warnSignedOutCLI(ctx context.Context, w io.Writer, cli string) {
	if strings.EqualFold(cli, "claude") && setup.ClaudeSignedOut(ctx) {
		if prefersKorean() {
			fmt.Fprintln(w, "주의: 이 컴퓨터의 Claude Code에 로그인이 안 되어 있어서 봇이 답하지 못해요. 다른 창에서 claude를 실행해 /login으로 로그인해 주세요.")
			return
		}
		fmt.Fprintln(w, "Warning: Claude Code is not signed in on this computer, so the bot cannot answer. Run claude in another window and sign in with /login.")
	}
}
