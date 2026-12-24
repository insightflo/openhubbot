package setup

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

const doctorTestPeerToken = "ohb_pt_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"

func doctorPeerTokenHub(t *testing.T) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/health" {
			fmt.Fprint(w, "ok")
			return
		}
		w.WriteHeader(404)
	}))
}

func TestDoctorReportsSavedPeerTokenAndHubEnvHint(t *testing.T) {
	ts := doctorPeerTokenHub(t)
	defer ts.Close()
	stateDir := t.TempDir()
	state := map[string]any{"peer_id": "p1", "peer_token": doctorTestPeerToken}
	b, _ := json.Marshal(state)
	if err := os.WriteFile(filepath.Join(stateDir, "state.json"), b, 0600); err != nil {
		t.Fatal(err)
	}
	for _, jsonOut := range []bool{true, false} {
		out, ok := DoctorWithOptions(context.Background(), DoctorOptions{
			BrokerURL: ts.URL, BrokerAuth: "Bearer hubtok", CDPEndpoint: "off",
			AttachmentDir: t.TempDir(), StateDir: stateDir, JSON: jsonOut,
		})
		if !ok {
			t.Fatalf("doctor not ok: %s", out)
		}
		if strings.Contains(out, doctorTestPeerToken) || strings.Contains(out, "hubtok") {
			t.Fatalf("doctor leaked a token: %s", out)
		}
		if !strings.Contains(out, "hub.env") || !strings.Contains(out, "remove the master hub token") {
			t.Fatalf("missing hub.env hint: %s", out)
		}
		if jsonOut {
			var rep Report
			if err := json.Unmarshal([]byte(out), &rep); err != nil {
				t.Fatal(err)
			}
			if rep.HubAuth != "peer-token" {
				t.Fatalf("hub_auth = %q", rep.HubAuth)
			}
			if c := findCheck(rep.Checks, "peer_token"); c == nil || c.Status != "ok" || c.Next != PeerTokenHubEnvHint {
				t.Fatalf("peer_token check = %+v", c)
			}
		} else if !strings.Contains(out, "auth: peer-token") {
			t.Fatalf("text output missing auth: peer-token: %s", out)
		}
	}
}

func TestDoctorPeerTokenDetectedFromBrokerAuthPrefix(t *testing.T) {
	ts := doctorPeerTokenHub(t)
	defer ts.Close()
	out, _ := DoctorWithOptions(context.Background(), DoctorOptions{
		BrokerURL: ts.URL, BrokerAuth: "Bearer " + doctorTestPeerToken, CDPEndpoint: "off",
		AttachmentDir: t.TempDir(), JSON: true,
	})
	var rep Report
	if err := json.Unmarshal([]byte(out), &rep); err != nil {
		t.Fatal(err)
	}
	if rep.HubAuth != "peer-token" || findCheck(rep.Checks, "peer_token") == nil {
		t.Fatalf("report = %+v", rep)
	}
}

func TestDoctorWithoutPeerTokenKeepsConfiguredAuth(t *testing.T) {
	ts := doctorPeerTokenHub(t)
	defer ts.Close()
	out, _ := DoctorWithOptions(context.Background(), DoctorOptions{
		BrokerURL: ts.URL, BrokerAuth: "Bearer hubtok", CDPEndpoint: "off",
		AttachmentDir: t.TempDir(), StateDir: t.TempDir(), JSON: true,
	})
	var rep Report
	if err := json.Unmarshal([]byte(out), &rep); err != nil {
		t.Fatal(err)
	}
	if rep.HubAuth != "configured" || findCheck(rep.Checks, "peer_token") != nil {
		t.Fatalf("report = %+v", rep)
	}
}
