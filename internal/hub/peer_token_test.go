package hub

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
)

const (
	testHubToken   = "hubtok"
	testPeerToken1 = "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
	testPeerToken2 = "ohb_pt_BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
)

func newPeerTokenClient(t *testing.T, server string) *Client {
	t.Helper()
	return New(config.Config{BrokerURL: server, BrokerAuth: testHubToken, Name: "tester", StateDir: t.TempDir()})
}

func readStateFile(t *testing.T, dir string) map[string]any {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(dir, "state.json"))
	if err != nil {
		t.Fatalf("read state: %v", err)
	}
	var st map[string]any
	if err := json.Unmarshal(b, &st); err != nil {
		t.Fatalf("decode state: %v", err)
	}
	return st
}

func TestPeerTokenStateSaveLoadClear0600(t *testing.T) {
	c := newPeerTokenClient(t, "http://127.0.0.1:1")
	if err := c.SavePeerID("p1"); err != nil {
		t.Fatal(err)
	}
	if err := c.SavePeerToken("Bearer " + testPeerToken1); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(filepath.Join(c.StateDir, "state.json"))
	if err != nil {
		t.Fatal(err)
	}
	if perm := info.Mode().Perm(); perm != 0o600 {
		t.Fatalf("state.json perm = %o, want 600", perm)
	}
	st := readStateFile(t, c.StateDir)
	if st["peer_token"] != testPeerToken1 || st["peer_id"] != "p1" {
		t.Fatalf("state = %v", st)
	}
	if got := c.LoadPeerToken(); got != testPeerToken1 {
		t.Fatalf("LoadPeerToken = %q", got)
	}
	// A token saved under another alias is not reused (mirrors peer_id).
	other := New(config.Config{BrokerURL: c.BaseURL, BrokerAuth: testHubToken, Name: "someone-else", StateDir: c.StateDir})
	if got := other.LoadPeerToken(); got != "" {
		t.Fatalf("other alias loaded %q", got)
	}
	// clearPeerTokenIf keeps a different (newer) token.
	if err := c.clearPeerTokenIf(testPeerToken2); err != nil {
		t.Fatal(err)
	}
	if c.LoadPeerToken() != testPeerToken1 {
		t.Fatal("clearPeerTokenIf removed a token it did not match")
	}
	if err := c.ClearPeerToken(); err != nil {
		t.Fatal(err)
	}
	st = readStateFile(t, c.StateDir)
	if _, ok := st["peer_token"]; ok {
		t.Fatalf("peer_token not cleared: %v", st)
	}
	if st["peer_id"] != "p1" {
		t.Fatalf("clearing the token must keep peer_id: %v", st)
	}
	if info, _ := os.Stat(filepath.Join(c.StateDir, "state.json")); info.Mode().Perm() != 0o600 {
		t.Fatalf("perm after clear = %o", info.Mode().Perm())
	}
}

// fakeHub records register payloads and the Authorization of every request.
type fakeHub struct {
	mu        sync.Mutex
	registers []map[string]any
	auths     map[string][]string
	issue     []string // tokens to hand out, in order
	rejected  map[string]bool
}

func (f *fakeHub) handler(t *testing.T) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		auth := r.Header.Get("Authorization")
		f.mu.Lock()
		if f.auths == nil {
			f.auths = map[string][]string{}
		}
		f.auths[r.URL.Path] = append(f.auths[r.URL.Path], auth)
		rejected := f.rejected[strings.TrimPrefix(auth, "Bearer ")]
		f.mu.Unlock()
		if rejected {
			w.WriteHeader(http.StatusUnauthorized)
			fmt.Fprint(w, `{"error":"unauthorized"}`)
			return
		}
		switch r.URL.Path {
		case "/register":
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			f.mu.Lock()
			f.registers = append(f.registers, body)
			resp := map[string]any{"id": "peer1"}
			if body["issue_peer_token"] == true && auth == "Bearer "+testHubToken && len(f.issue) > 0 {
				resp["peer_token"] = f.issue[0]
				f.issue = f.issue[1:]
			}
			f.mu.Unlock()
			_ = json.NewEncoder(w).Encode(resp)
		case "/heartbeat":
			fmt.Fprint(w, `{"ok":true}`)
		default:
			fmt.Fprint(w, `{}`)
		}
	})
}

func (f *fakeHub) authsFor(path string) []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]string(nil), f.auths[path]...)
}

func TestRegisterWithoutPeerTokenModeIsUnchanged(t *testing.T) {
	f := &fakeHub{issue: []string{testPeerToken1}}
	ts := httptest.NewServer(f.handler(t))
	defer ts.Close()
	c := newPeerTokenClient(t, ts.URL)
	if _, err := c.Register(context.Background()); err != nil {
		t.Fatal(err)
	}
	if _, ok := f.registers[0]["issue_peer_token"]; ok {
		t.Fatalf("issue_peer_token sent without opt-in: %v", f.registers[0])
	}
	if c.authValue() != "Bearer "+testHubToken || c.UsingPeerToken() {
		t.Fatalf("auth changed: %q", c.authValue())
	}
	if _, ok := readStateFile(t, c.StateDir)["peer_token"]; ok {
		t.Fatal("peer_token saved without opt-in")
	}
}

func TestRegisterIssuesSavesAndSwapsToPeerToken(t *testing.T) {
	f := &fakeHub{issue: []string{testPeerToken1}}
	ts := httptest.NewServer(f.handler(t))
	defer ts.Close()
	c := newPeerTokenClient(t, ts.URL)
	if mode := c.EnablePeerToken(); mode != PeerTokenModeIssue {
		t.Fatalf("mode = %q", mode)
	}
	if !c.PeerTokenReissueNeeded() {
		t.Fatal("first start without a saved token should need issuance")
	}
	if _, err := c.Register(context.Background()); err != nil {
		t.Fatal(err)
	}
	if f.registers[0]["issue_peer_token"] != true {
		t.Fatalf("register payload = %v", f.registers[0])
	}
	if got := f.authsFor("/register"); len(got) != 1 || got[0] != "Bearer "+testHubToken {
		t.Fatalf("register must use the hub token: %v", got)
	}
	if c.authValue() != "Bearer "+testPeerToken1 || !c.UsingPeerToken() || c.PeerTokenReissueNeeded() {
		t.Fatalf("auth not swapped: %q", c.authValue())
	}
	st := readStateFile(t, c.StateDir)
	if st["peer_token"] != testPeerToken1 || st["peer_id"] != "peer1" {
		t.Fatalf("state = %v", st)
	}
	// Later requests carry the peer token; clones keep the hub token.
	if _, err := c.Heartbeat(context.Background(), "", "", ""); err != nil {
		t.Fatal(err)
	}
	if got := f.authsFor("/heartbeat"); got[len(got)-1] != "Bearer "+testPeerToken1 {
		t.Fatalf("heartbeat auth = %v", got)
	}
	if clone := c.Clone(); clone.Auth != "Bearer "+testHubToken {
		t.Fatalf("clone auth = %q", clone.Auth)
	}
	// A peer-token registration does not ask for another token.
	if _, err := c.Register(context.Background()); err != nil {
		t.Fatal(err)
	}
	if _, ok := f.registers[1]["issue_peer_token"]; ok {
		t.Fatalf("peer-token register asked for a token: %v", f.registers[1])
	}
}

func TestEnablePeerTokenUsesSavedTokenWithoutHubToken(t *testing.T) {
	dir := t.TempDir()
	seed := New(config.Config{BrokerURL: "http://127.0.0.1:1", Name: "tester", StateDir: dir})
	if err := seed.SavePeerToken(testPeerToken1); err != nil {
		t.Fatal(err)
	}
	// hub.env no longer holds the master token: the saved peer token is enough.
	c := New(config.Config{BrokerURL: "http://127.0.0.1:1", Name: "tester", StateDir: dir})
	if mode := c.EnablePeerToken(); mode != PeerTokenModeActive {
		t.Fatalf("mode = %q", mode)
	}
	if c.authValue() != "Bearer "+testPeerToken1 {
		t.Fatalf("auth = %q", c.authValue())
	}
	if c.peerTokenIssuable() || c.PeerTokenReissueNeeded() {
		t.Fatal("no hub token: nothing to issue with")
	}
	// No hub token to fall back to: a 401 is not retried.
	if c.fallbackFromPeerToken("Bearer " + testPeerToken1) {
		t.Fatal("fallback without a hub token")
	}
}

func TestPeerToken401FallsBackClearsAndReissues(t *testing.T) {
	f := &fakeHub{issue: []string{testPeerToken2}, rejected: map[string]bool{testPeerToken1: true}}
	ts := httptest.NewServer(f.handler(t))
	defer ts.Close()
	c := newPeerTokenClient(t, ts.URL)
	if err := c.SavePeerToken(testPeerToken1); err != nil {
		t.Fatal(err)
	}
	var logs []string
	c.PeerTokenLogger = func(s string) { logs = append(logs, s) }
	if mode := c.EnablePeerToken(); mode != PeerTokenModeActive {
		t.Fatalf("mode = %q", mode)
	}
	hb, err := c.Heartbeat(context.Background(), "peer1", "", "")
	if err != nil || hb == nil || !hb.OK {
		t.Fatalf("heartbeat after fallback: %v %v", hb, err)
	}
	got := f.authsFor("/heartbeat")
	if len(got) != 2 || got[0] != "Bearer "+testPeerToken1 || got[1] != "Bearer "+testHubToken {
		t.Fatalf("heartbeat auths = %v", got)
	}
	if _, ok := readStateFile(t, c.StateDir)["peer_token"]; ok {
		t.Fatal("rejected peer token still saved")
	}
	if !c.PeerTokenReissueNeeded() {
		t.Fatal("fallback should mark a re-issue")
	}
	if _, err := c.Register(context.Background()); err != nil {
		t.Fatal(err)
	}
	if c.authValue() != "Bearer "+testPeerToken2 || readStateFile(t, c.StateDir)["peer_token"] != testPeerToken2 {
		t.Fatalf("reissue: auth=%q", c.authValue())
	}
	for _, l := range logs {
		if strings.Contains(l, "ohb_pt_") {
			t.Fatalf("log leaked a token: %q", l)
		}
	}
}

func TestStreamEvents401FallsBackToHubToken(t *testing.T) {
	var mu sync.Mutex
	var auths []string
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		auths = append(auths, r.Header.Get("Authorization"))
		mu.Unlock()
		if r.Header.Get("Authorization") != "Bearer "+testHubToken {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.Header().Set("Content-Type", "text/event-stream")
		fmt.Fprint(w, "event: ping\ndata: {}\n\n")
		w.(http.Flusher).Flush()
		<-r.Context().Done()
	}))
	defer ts.Close()
	c := newPeerTokenClient(t, ts.URL)
	if err := c.SavePeerToken(testPeerToken1); err != nil {
		t.Fatal(err)
	}
	c.EnablePeerToken()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	got := make(chan struct{}, 1)
	go func() {
		_ = c.StreamEvents(ctx, "peer1", func(Event) {
			select {
			case got <- struct{}{}:
			default:
			}
		})
	}()
	select {
	case <-got:
	case <-ctx.Done():
		t.Fatal("no event after 401 fallback")
	}
	cancel()
	mu.Lock()
	defer mu.Unlock()
	if len(auths) < 2 || auths[0] != "Bearer "+testPeerToken1 || auths[1] != "Bearer "+testHubToken {
		t.Fatalf("sse auths = %v", auths)
	}
}
