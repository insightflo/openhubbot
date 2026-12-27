package setup

import (
	"context"
	"encoding/json"
	"os/exec"
	"time"
)

// ClaudeSignedOut is true only when the Claude CLI itself reports that nobody is
// signed in. An older CLI without that command, or a slow answer, is not a no.
func ClaudeSignedOut(ctx context.Context) bool {
	ctx, cancel := context.WithTimeout(ctx, 8*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "claude", "auth", "status", "--json")
	cmd.WaitDelay = time.Second
	out, _ := cmd.Output() // signed out exits non-zero and still prints JSON
	var status struct {
		LoggedIn *bool `json:"loggedIn"`
	}
	return json.Unmarshal(out, &status) == nil && status.LoggedIn != nil && !*status.LoggedIn
}
