package connect

import (
	"context"
	"encoding/json"
	"errors"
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

type revokedDaemonHub struct {
	mu       sync.Mutex
	auths    []string
	paths    []string
	revoked  string
	active   chan struct{}
	revokeAt chan struct{}
}

func (f *revokedDaemonHub) isRevoked() bool {
	if f.revokeAt == nil {
		return true
	}
	select {
	case <-f.revokeAt:
		return true
	default:
		return false
	}
}

func (f *revokedDaemonHub) handler() http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		auth := r.Header.Get("Authorization")
		f.mu.Lock()
		f.auths = append(f.auths, auth)
		f.paths = append(f.paths, r.URL.Path)
		f.mu.Unlock()
		if auth == "Bearer "+f.revoked && f.isRevoked() {
			w.WriteHeader(http.StatusUnauthorized)
			fmt.Fprint(w, `{"error":"peer_token_revoked","message":"revoked"}`)
			return
		}
		switch r.URL.Path {
		case "/register":
			_ = json.NewEncoder(w).Encode(map[string]any{"id": "peer1", "peer_token": "ohb_pt_ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ"})
		case "/events":
			if f.active != nil {
				select {
				case f.active <- struct{}{}:
				default:
				}
			}
			w.Header().Set("Content-Type", "text/event-stream")
			w.(http.Flusher).Flush()
			for !f.isRevoked() {
				select {
				case <-r.Context().Done():
					return
				case <-time.After(10 * time.Millisecond):
				}
			}
		default:
			fmt.Fprint(w, `{"ok":true,"messages":[]}`)
		}
	})
}

func (f *revokedDaemonHub) assertNoHubTokenOrRegisterAfterRevoke(t *testing.T, allowRegisterBefore int) {
	t.Helper()
	f.mu.Lock()
	defer f.mu.Unlock()
	registers := 0
	for i, a := range f.auths {
		if a == "Bearer hubtok" {
			t.Fatalf("request %s fell back to the hub token after revocation: %v", f.paths[i], f.paths)
		}
		if f.paths[i] == "/register" {
			registers++
		}
	}
	if registers > allowRegisterBefore {
		t.Fatalf("re-registered after revocation: %v", f.paths)
	}
}

func runRevokedDaemon(t *testing.T, f *revokedDaemonHub, hbInterval time.Duration) (error, []string) {
	t.Helper()
	ts := httptest.NewServer(f.handler())
	defer ts.Close()
	hc := hub.New(config.Config{BrokerURL: ts.URL, BrokerAuth: "hubtok", Name: "tester", StateDir: t.TempDir()})
	if err := hc.SavePeerToken(f.revoked); err != nil {
		t.Fatal(err)
	}
	if err := hc.SavePeerID("peer1"); err != nil {
		t.Fatal(err)
	}
	hc.EnablePeerToken()
	d := NewDaemon(hc, noopPeerTokenHandler{})
	d.PollInterval = time.Hour
	d.HeartbeatInterval = hbInterval
	var logMu sync.Mutex
	var logs []string
	d.Logger = func(s string) { logMu.Lock(); logs = append(logs, s); logMu.Unlock() }
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	err := d.Run(ctx)
	if ctx.Err() != nil {
		t.Fatal("daemon did not stop on peer_token_revoked")
	}
	logMu.Lock()
	defer logMu.Unlock()
	return err, append([]string(nil), logs...)
}

func assertRevokedStopLog(t *testing.T, err error, logs []string) {
	t.Helper()
	if !errors.Is(err, hub.ErrPeerTokenRevoked) {
		t.Fatalf("Run err = %v, want ErrPeerTokenRevoked", err)
	}
	n := 0
	for _, l := range logs {
		if l == hub.PeerTokenRevokedStopMessage {
			n++
		}
	}
	if n != 1 {
		t.Fatalf("stop message logged %d times: %v", n, logs)
	}
}

func TestDaemonStopsOnRevokedPeerTokenAtStart(t *testing.T) {
	f := &revokedDaemonHub{revoked: "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"}
	err, logs := runRevokedDaemon(t, f, time.Hour)
	assertRevokedStopLog(t, err, logs)
	f.assertNoHubTokenOrRegisterAfterRevoke(t, 1)
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, p := range f.paths {
		if p == "/unregister" || p == "/events" {
			t.Fatalf("revoked daemon must not start SSE or unregister: %v", f.paths)
		}
	}
}

func TestDaemonStopsWhenHeartbeatSeesRevocation(t *testing.T) {
	f := &revokedDaemonHub{
		revoked:  "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
		active:   make(chan struct{}, 1),
		revokeAt: make(chan struct{}),
	}
	go func() { <-f.active; close(f.revokeAt) }()
	err, logs := runRevokedDaemon(t, f, 50*time.Millisecond)
	assertRevokedStopLog(t, err, logs)
	f.assertNoHubTokenOrRegisterAfterRevoke(t, 1)
}
