package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

func TestApprovalSummaryStaysWithTheCard(t *testing.T) {
	for _, tc := range []struct{ in, rest, global []string }{
		{[]string{"approval", "request", "Deploy?", "--summary", "why"}, []string{"approval", "request", "Deploy?", "-summary", "why"}, nil},
		{[]string{"--name", "approval", "approval-request", "Deploy?", "--summary=why"}, []string{"approval-request", "Deploy?", "-summary=why"}, []string{"--name", "approval"}},
		{[]string{"--summary", "me", "approval", "request", "x"}, []string{"approval", "request", "x"}, []string{"--summary", "me"}},
		{[]string{"connect", "--summary", "approval"}, []string{"connect"}, []string{"--summary", "approval"}},
	} {
		global, rest := extractGlobalArgs(protectApprovalSummaryFlag(tc.in))
		if !reflect.DeepEqual(rest, tc.rest) || !reflect.DeepEqual(global, tc.global) {
			t.Errorf("%v: global=%v rest=%v", tc.in, global, rest)
		}
	}
}

func TestDefaultBotName(t *testing.T) {
	for _, tc := range []struct{ cli, cwd, want string }{
		{"claude", "/home/me/My App", "claude-my-app-macbook"},
		{"codex", "/home/me", "codex-macbook"},
		{"claude", "/home/me/새 프로젝트", "claude-새-프로젝트-macbook"},
		{"claude", "/", "claude-macbook"},
		{"claude", "/x/" + strings.Repeat("a", 80), "claude-" + strings.Repeat("a", 20) + "-macbook"},
	} {
		if got := defaultBotName(tc.cli, tc.cwd, "/home/me", "MacBook.local"); got != tc.want {
			t.Errorf("%s in %s: %q, want %q", tc.cli, tc.cwd, got, tc.want)
		}
	}
}

func TestUnnamedBotGetsItsOwnStateUnlessOneExists(t *testing.T) {
	home := t.TempDir()
	t.Setenv("HOME", home)
	t.Setenv("USERPROFILE", home)
	for _, key := range []string{"CLAUDE_PEERS_NAME", "PEERS_STATE_DIR", "CLAUDE_PEERS_STATE_DIR", "OPENBOT_AGENT_ID", "PEERS_BRIDGE_AGENT_ID", "HC_TERMINAL_ID", "HERDR_TERMINAL_ID"} {
		t.Setenv(key, "")
	}
	shared := filepath.Join(home, ".peers-bridge", "client")
	named := func(name string) (config.Config, *hub.Client) {
		cfg, err := config.Resolve(config.Options{Name: name})
		if err != nil {
			t.Fatal(err)
		}
		hc := hub.New(cfg)
		if err := nameUnnamedBot(hc, &cfg, "claude", filepath.Join(home, "app")); err != nil {
			t.Fatal(err)
		}
		return cfg, hc
	}
	cfg, hc := named("")
	if !strings.HasPrefix(cfg.Name, "claude-app") || hc.Name != cfg.Name || cfg.StateDir == shared || hc.StateDir != cfg.StateDir {
		t.Fatalf("unnamed: %+v %s %s", cfg, hc.Name, hc.StateDir)
	}
	if cfg, _ := named("scout"); cfg.Name != "scout" {
		t.Fatalf("given name changed: %s", cfg.Name)
	}
	if err := os.WriteFile(filepath.Join(shared, "state.json"), []byte(`{"peer_id":"abc"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if cfg, hc := named(""); cfg.Name != "" || hc.Name != "peers" || hc.StateDir != shared {
		t.Fatalf("existing bot renamed: %+v %s", cfg, hc.Name)
	}
	t.Setenv("PEERS_STATE_DIR", shared)
	if cfg, hc := named(""); cfg.Name != "" || hc.Name != "peers" {
		t.Fatalf("existing bot renamed with an explicit state folder: %+v %s", cfg, hc.Name)
	}
	t.Setenv("PEERS_STATE_DIR", "")
	if err := os.WriteFile(filepath.Join(cfg.StateDir, "state.json"), []byte(`{"peer_id":"own"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	if again, _ := named(""); again.Name != cfg.Name || again.StateDir != cfg.StateDir {
		t.Fatalf("bot with its own state lost it: %+v", again)
	}
}

func TestConnectSaysItIsConnectedAndWarnsWhenSignedOut(t *testing.T) {
	bin := t.TempDir()
	t.Setenv("PATH", bin+string(os.PathListSeparator)+os.Getenv("PATH"))
	t.Setenv("LC_ALL", "en_US.UTF-8")
	write := func(body string) {
		if err := os.WriteFile(filepath.Join(bin, "claude"), []byte("#!/bin/sh\n"+body+"\n"), 0o755); err != nil {
			t.Fatal(err)
		}
	}
	warned := func() string {
		var out bytes.Buffer
		warnSignedOutCLI(context.Background(), &out, "claude")
		return out.String()
	}
	write(`echo '{"loggedIn": false}'; exit 1`)
	if !strings.Contains(warned(), "/login") {
		t.Fatal("no warning when signed out")
	}
	for _, body := range []string{`echo '{"loggedIn": true}'`, `echo unknown command; exit 1`} {
		write(body)
		if got := warned(); got != "" {
			t.Fatalf("%s: unexpected warning %q", body, got)
		}
	}
	var out bytes.Buffer
	printConnected(&out, "claude-app", "abc", "http://127.0.0.1:7899", "claude")
	if !strings.Contains(out.String(), "Connected as claude-app (abc)") {
		t.Fatal(out.String())
	}
}
