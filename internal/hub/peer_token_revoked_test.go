package hub

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

const revokedBody = `{"error":"peer_token_revoked","message":"This peer token was revoked by the operator. Run 'peers connect --reissue-peer-token' to reconnect."}`

// revokedHub answers 401 peer_token_revoked for testPeerToken1 and records
// every Authorization header per path.
func revokedHub(t *testing.T) (*httptest.Server, func() map[string][]string) {
	t.Helper()
	var mu sync.Mutex
	auths := map[string][]string{}
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		auth := r.Header.Get("Authorization")
		mu.Lock()
		auths[r.URL.Path] = append(auths[r.URL.Path], auth)
		mu.Unlock()
		if auth == "Bearer "+testPeerToken1 {
			w.WriteHeader(http.StatusUnauthorized)
			fmt.Fprint(w, revokedBody)
			return
		}
		fmt.Fprint(w, `{"ok":true,"id":"peer1","peer_token":"`+testPeerToken2+`"}`)
	}))
	t.Cleanup(ts.Close)
	return ts, func() map[string][]string {
		mu.Lock()
		defer mu.Unlock()
		out := map[string][]string{}
		for k, v := range auths {
			out[k] = append([]string(nil), v...)
		}
		return out
	}
}

func TestPeerTokenRevokedStopsWithoutHubTokenFallback(t *testing.T) {
	ts, auths := revokedHub(t)
	c := newPeerTokenClient(t, ts.URL)
	if err := c.SavePeerToken(testPeerToken1); err != nil {
		t.Fatal(err)
	}
	if mode := c.EnablePeerToken(); mode != PeerTokenModeActive {
		t.Fatalf("mode = %q", mode)
	}
	_, err := c.Heartbeat(context.Background(), "peer1", "", "")
	if !errors.Is(err, ErrPeerTokenRevoked) || !IsHTTPStatus(err, 401) {
		t.Fatalf("heartbeat err = %v, want ErrPeerTokenRevoked wrapping a 401", err)
	}
	if !c.PeerTokenRevoked() || c.PeerTokenReissueNeeded() {
		t.Fatalf("revoked=%v reissueNeeded=%v", c.PeerTokenRevoked(), c.PeerTokenReissueNeeded())
	}
	// Registering again must not ask for (or adopt) a new token.
	if _, err := c.Register(context.Background()); !errors.Is(err, ErrPeerTokenRevoked) {
		t.Fatalf("register err = %v", err)
	}
	for path, got := range auths() {
		for _, a := range got {
			if a != "Bearer "+testPeerToken1 {
				t.Fatalf("%s was retried with %q after revocation", path, a)
			}
		}
	}
	if n := len(auths()["/heartbeat"]); n != 1 {
		t.Fatalf("heartbeat sent %d times, want 1", n)
	}
	if c.authValue() != "Bearer "+testPeerToken1 {
		t.Fatalf("auth switched to %q", c.authValue())
	}
	// The saved token stays, so a plain restart hits the revocation again
	// instead of finding no token and auto-issuing a new one.
	if got := c.LoadPeerToken(); got != testPeerToken1 {
		t.Fatalf("saved token = %q, want the revoked token kept", got)
	}
}

func TestStreamEventsPeerTokenRevokedReturnsWithoutFallback(t *testing.T) {
	ts, auths := revokedHub(t)
	c := newPeerTokenClient(t, ts.URL)
	if err := c.SavePeerToken(testPeerToken1); err != nil {
		t.Fatal(err)
	}
	c.EnablePeerToken()
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	err := c.StreamEvents(ctx, "peer1", func(Event) {})
	if !errors.Is(err, ErrPeerTokenRevoked) {
		t.Fatalf("StreamEvents err = %v", err)
	}
	if got := auths()["/events"]; len(got) != 1 {
		t.Fatalf("sse attempts = %v, want exactly one", got)
	}
}

func TestPlainUnauthorizedIsNotRevocation(t *testing.T) {
	for _, body := range []string{`{"error":"unauthorized"}`, ``, `not json`, `{"error":"peer_token_revoked_x"}`} {
		if isPeerTokenRevokedResponse(401, []byte(body)) {
			t.Fatalf("%q treated as revocation", body)
		}
	}
	if isPeerTokenRevokedResponse(403, []byte(revokedBody)) {
		t.Fatal("non-401 treated as revocation")
	}
	if !isPeerTokenRevokedResponse(401, []byte(revokedBody)) {
		t.Fatal("revoked body not recognised")
	}
	if !strings.Contains(PeerTokenRevokedStopMessage, "--reissue-peer-token") {
		t.Fatal("stop message must name --reissue-peer-token")
	}
}
