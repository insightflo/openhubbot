package setup

import (
	"context"
	"os"
	"path/filepath"
	"testing"
)

func TestDoctorReportsSignedOutClaudeAndOwnEnvFile(t *testing.T) {
	bin := t.TempDir()
	t.Setenv("PATH", bin)
	if err := os.WriteFile(filepath.Join(bin, "claude"), []byte("#!/bin/sh\necho '{\"loggedIn\": false}'\nexit 1\n"), 0o755); err != nil {
		t.Fatal(err)
	}
	if !ClaudeSignedOut(context.Background()) {
		t.Fatal("signed-out CLI not recognised")
	}
	env := filepath.Join(t.TempDir(), "hub.env")
	if err := os.WriteFile(env, []byte("CLAUDE_PEERS_BROKER_URL=http://127.0.0.1:7899\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	t.Setenv("CLAUDE_PEERS_BROKER_URL", "http://127.0.0.1:7899") // as loaded from the file
	if ef, check := checkEnvFile(env, ""); check.Status != "ok" || len(ef.ShadowedKeys) != 0 {
		t.Fatalf("own value reported as shadowed: %+v", check)
	}
	t.Setenv("CLAUDE_PEERS_BROKER_URL", "http://other.example")
	if ef, _ := checkEnvFile(env, ""); len(ef.ShadowedKeys) != 1 {
		t.Fatalf("different value not reported: %+v", ef)
	}
}
