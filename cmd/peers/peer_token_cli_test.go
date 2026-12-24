package main

import (
	"bytes"
	"context"
	"strings"
	"testing"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

func TestConnectHelpDocumentsUsePeerToken(t *testing.T) {
	var out, errBuf bytes.Buffer
	if code := cmdConnectWithIO(context.Background(), nil, config.Config{StateDir: t.TempDir()}, []string{"--help"}, &out, &errBuf); code != 0 {
		t.Fatalf("help exit %d: %s", code, errBuf.String())
	}
	for _, want := range []string{"-use-peer-token", "PEERS_USE_PEER_TOKEN", "-reissue-peer-token", "implies --use-peer-token"} {
		if !strings.Contains(out.String(), want) {
			t.Fatalf("connect help missing %q:\n%s", want, out.String())
		}
	}
}

func TestEnableConnectPeerTokenModes(t *testing.T) {
	newClient := func(auth, dir string) *hub.Client {
		return hub.New(config.Config{BrokerURL: "http://127.0.0.1:1", BrokerAuth: auth, Name: "tester", StateDir: dir})
	}
	// Off: nothing changes, nothing printed.
	var buf bytes.Buffer
	c := newClient("hubtok", t.TempDir())
	enableConnectPeerToken(c, false, false, &buf)
	if buf.Len() != 0 || c.PeerTokenReissueNeeded() {
		t.Fatalf("disabled mode changed state: %q", buf.String())
	}
	// On without a saved token: the next registration asks for one.
	buf.Reset()
	c = newClient("hubtok", t.TempDir())
	enableConnectPeerToken(c, true, false, &buf)
	if !c.PeerTokenReissueNeeded() || !strings.Contains(buf.String(), "registering with the hub token") {
		t.Fatalf("issue mode: %q", buf.String())
	}
	// On with a saved token: in use at once, plus the hub.env hint.
	buf.Reset()
	dir := t.TempDir()
	const tok = "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
	if err := newClient("", dir).SavePeerToken(tok); err != nil {
		t.Fatal(err)
	}
	c = newClient("hubtok", dir)
	enableConnectPeerToken(c, true, false, &buf)
	out := buf.String()
	if !c.UsingPeerToken() || !strings.Contains(out, "hub_auth: peer-token") || !strings.Contains(out, "hub.env") {
		t.Fatalf("active mode: %q", out)
	}
	if strings.Contains(out, tok) || strings.Contains(out, "hubtok") {
		t.Fatalf("connect log leaked a token: %q", out)
	}
}

func TestEnableConnectPeerTokenReissueClearsSavedToken(t *testing.T) {
	dir := t.TempDir()
	newClient := func(auth string) *hub.Client {
		return hub.New(config.Config{BrokerURL: "http://127.0.0.1:1", BrokerAuth: auth, Name: "tester", StateDir: dir})
	}
	const tok = "ohb_pt_RRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRRR"
	if err := newClient("").SavePeerToken(tok); err != nil {
		t.Fatal(err)
	}
	// Without --reissue-peer-token the saved (possibly revoked) token is used
	// as is: nothing is re-issued automatically.
	var buf bytes.Buffer
	c := newClient("hubtok")
	enableConnectPeerToken(c, true, false, &buf)
	if !c.UsingPeerToken() || c.PeerTokenReissueNeeded() {
		t.Fatalf("plain start must keep the saved token: %q", buf.String())
	}
	// --reissue-peer-token clears it and registers on the hub token for a new one.
	buf.Reset()
	c = newClient("hubtok")
	enableConnectPeerToken(c, true, true, &buf)
	if c.UsingPeerToken() || !c.PeerTokenReissueNeeded() {
		t.Fatalf("reissue must fall back to the hub token and request a new token: %q", buf.String())
	}
	if got := newClient("").LoadPeerToken(); got != "" {
		t.Fatalf("saved peer token not cleared: %q", got)
	}
	if out := buf.String(); !strings.Contains(out, "--reissue-peer-token: cleared") || strings.Contains(out, tok) || strings.Contains(out, "hubtok") {
		t.Fatalf("reissue log: %q", out)
	}
}
