package hub

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/insightflo/peers-bridge/internal/config"
)

func TestResumeTicketIsPerHubAndName(t *testing.T) {
	var bodies []map[string]any
	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		_ = json.NewDecoder(r.Body).Decode(&body)
		bodies = append(bodies, body)
		out := map[string]any{"id": "id-" + body["logical_name"].(string)}
		if body["resumable"] == true && body["resume_key"] == nil {
			out["resume_key"] = "key-" + body["logical_name"].(string)
		}
		_ = json.NewEncoder(w).Encode(out)
	})
	one, two := httptest.NewServer(handler), httptest.NewServer(handler)
	defer one.Close()
	defer two.Close()
	dir := t.TempDir()
	register := func(url, name, kind string) map[string]any {
		t.Helper()
		c := New(config.Config{BrokerURL: url, Name: name, StateDir: dir})
		c.Kind = kind
		if _, err := c.Register(context.Background()); err != nil {
			t.Fatal(err)
		}
		return bodies[len(bodies)-1]
	}

	if got := register(one.URL, "a", "peer"); got["resumable"] != true || got["resume_key"] != nil {
		t.Fatalf("first registration: %v", got)
	}
	if got := register(one.URL, "A", "peer"); got["resume_peer_id"] != "id-a" || got["resume_key"] != "key-a" {
		t.Fatalf("same bot must present its ticket: %v", got)
	}
	// Another bot sharing the state directory, and another hub, never see it.
	if got := register(one.URL, "b", "peer"); got["resume_key"] != nil {
		t.Fatalf("other name got a ticket: %v", got)
	}
	if got := register(two.URL, "a", "peer"); got["resume_key"] != nil {
		t.Fatalf("other hub got a ticket: %v", got)
	}
	if got := register(one.URL, "a", "peer"); got["resume_key"] != "key-a" {
		t.Fatalf("ticket lost: %v", got)
	}
	if got := register(one.URL, "a", "openbot-host"); got["resumable"] != nil || got["resume_key"] != nil {
		t.Fatalf("durable kinds do not use tickets: %v", got)
	}
}
