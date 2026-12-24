package connect

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

type noopPeerTokenHandler struct{}

func (noopPeerTokenHandler) HandleMessages(context.Context, []hub.Message) error { return nil }
func (noopPeerTokenHandler) Interrupt(string)                                    {}

// runDaemonUntilSSE runs a Daemon against a fake hub and returns the
// Authorization header of the first /events request.
func runDaemonUntilSSE(t *testing.T, seedToken string, rejected map[string]bool, issue []string) (string, []map[string]any) {
	t.Helper()
	const hubToken = "hubtok"
	var mu sync.Mutex
	var registers []map[string]any
	sseAuth := make(chan string, 1)
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		auth := r.Header.Get("Authorization")
		mu.Lock()
		isRejected := rejected[auth]
		mu.Unlock()
		if isRejected {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		switch r.URL.Path {
		case "/register":
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			mu.Lock()
			registers = append(registers, body)
			resp := map[string]any{"id": "peer1"}
			if body["issue_peer_token"] == true && auth == "Bearer "+hubToken && len(issue) > 0 {
				resp["peer_token"] = issue[0]
				issue = issue[1:]
			}
			mu.Unlock()
			_ = json.NewEncoder(w).Encode(resp)
		case "/events":
			select {
			case sseAuth <- auth:
			default:
			}
			w.Header().Set("Content-Type", "text/event-stream")
			w.(http.Flusher).Flush()
			<-r.Context().Done()
		default:
			fmt.Fprint(w, `{"ok":true,"messages":[]}`)
		}
	}))
	defer ts.Close()
	hc := hub.New(config.Config{BrokerURL: ts.URL, BrokerAuth: hubToken, Name: "tester", StateDir: t.TempDir()})
	if seedToken != "" {
		if err := hc.SavePeerToken(seedToken); err != nil {
			t.Fatal(err)
		}
	}
	hc.EnablePeerToken()
	d := NewDaemon(hc, noopPeerTokenHandler{})
	d.PollInterval = time.Hour
	d.HeartbeatInterval = time.Hour
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	done := make(chan struct{})
	go func() { _ = d.Run(ctx); close(done) }()
	var got string
	select {
	case got = <-sseAuth:
	case <-ctx.Done():
		t.Fatal("SSE never started")
	}
	cancel()
	<-done
	mu.Lock()
	defer mu.Unlock()
	return got, append([]map[string]any(nil), registers...)
}

func TestDaemonSwapsToIssuedPeerTokenBeforeSSE(t *testing.T) {
	const issued = "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
	auth, regs := runDaemonUntilSSE(t, "", nil, []string{issued})
	if auth != "Bearer "+issued {
		t.Fatalf("SSE auth = %q, want the issued peer token", auth)
	}
	if len(regs) != 1 || regs[0]["issue_peer_token"] != true {
		t.Fatalf("registers = %v", regs)
	}
}

func TestDaemonReissuesAfterRejectedSavedPeerTokenBeforeSSE(t *testing.T) {
	const stale = "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
	const fresh = "ohb_pt_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
	auth, regs := runDaemonUntilSSE(t, stale, map[string]bool{"Bearer " + stale: true}, []string{fresh})
	if auth != "Bearer "+fresh {
		t.Fatalf("SSE auth = %q, want the re-issued peer token", auth)
	}
	// 1st register: stale token 401 -> retried on the hub token (no issue flag
	// in that payload); 2nd register asks for and receives a fresh token.
	if len(regs) != 2 || regs[1]["issue_peer_token"] != true {
		t.Fatalf("registers = %v", regs)
	}
}
