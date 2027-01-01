package connect

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

const (
	testGrokHostID  = "8n7u05s5"
	testGrokChildID = "70gey445"
)

type fakeGrokSendCall struct {
	BotName   string
	Prompt    string
	FilePaths []string
}

type fakeGrokDriver struct {
	mu sync.Mutex

	bots         []hub.AgentSpec
	listErr      error
	sendResult   *GrokSendResult
	sendErr      error
	sendCalls    []fakeGrokSendCall
	selectCalls  []string
	interrupts   int
	closed       bool
	snapshotName string
	snapshotRows []GrokAssistantRow
	snapshotBusy bool
	snapshotErr  error
	snapshotFn   func(ctx context.Context) (string, []GrokAssistantRow, bool, string, error)
	sendFn       func(ctx context.Context, botName, prompt string, opts GrokSendOptions) (*GrokSendResult, error)
	fetchFn      func(ctx context.Context, src, fallbackKind string) ([]byte, string, string, error)
	sendBlock    chan struct{}
	sendStarted  chan struct{}
}

func (f *fakeGrokDriver) ListBots(ctx context.Context) ([]hub.AgentSpec, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.listErr != nil {
		return nil, f.listErr
	}
	return append([]hub.AgentSpec(nil), f.bots...), nil
}

func (f *fakeGrokDriver) SelectBot(ctx context.Context, botName string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.selectCalls = append(f.selectCalls, botName)
	return nil
}

func (f *fakeGrokDriver) SnapshotTranscript(ctx context.Context) (*GrokTranscriptSnapshot, error) {
	return &GrokTranscriptSnapshot{}, nil
}

func (f *fakeGrokDriver) SnapshotActiveBot(ctx context.Context) (string, []GrokAssistantRow, bool, string, error) {
	f.mu.Lock()
	fn := f.snapshotFn
	f.mu.Unlock()
	if fn != nil {
		return fn(ctx)
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.snapshotErr != nil {
		return "", nil, false, "", f.snapshotErr
	}
	name := f.snapshotName
	if name == "" {
		name = "Grok Bot"
	}
	return name, append([]GrokAssistantRow(nil), f.snapshotRows...), f.snapshotBusy, "", nil
}

func (f *fakeGrokDriver) SendAndWait(ctx context.Context, botName, prompt string, opts GrokSendOptions) (*GrokSendResult, error) {
	f.mu.Lock()
	f.sendCalls = append(f.sendCalls, fakeGrokSendCall{BotName: botName, Prompt: prompt, FilePaths: append([]string(nil), opts.FilePaths...)})
	fn := f.sendFn
	res := f.sendResult
	err := f.sendErr
	block := f.sendBlock
	started := f.sendStarted
	f.mu.Unlock()
	if fn != nil {
		return fn(ctx, botName, prompt, opts)
	}
	if started != nil {
		select {
		case started <- struct{}{}:
		default:
		}
	}
	if block != nil {
		select {
		case <-block:
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	if err != nil {
		return nil, err
	}
	if res == nil {
		res = &GrokSendResult{Text: "answer", DeliveredKeys: []string{"t1s1"}, BeforeKeys: []string{"t1s0"}}
	}
	copyRes := *res
	copyRes.Media = append([]GrokMedia(nil), res.Media...)
	copyRes.DeliveredKeys = append([]string(nil), res.DeliveredKeys...)
	copyRes.BeforeKeys = append([]string(nil), res.BeforeKeys...)
	return &copyRes, nil
}

func (f *fakeGrokDriver) Interrupt(ctx context.Context) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.interrupts++
	return true
}

func (f *fakeGrokDriver) FetchMediaBytes(ctx context.Context, src, fallbackKind string) ([]byte, string, string, error) {
	f.mu.Lock()
	fn := f.fetchFn
	f.mu.Unlock()
	if fn != nil {
		return fn(ctx, src, fallbackKind)
	}
	return nil, "", "", errors.New("unexpected media fetch")
}

func (f *fakeGrokDriver) Close() {
	f.mu.Lock()
	f.closed = true
	f.mu.Unlock()
}

func (f *fakeGrokDriver) counts() (sends, interrupts int, selects []string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.sendCalls), f.interrupts, append([]string(nil), f.selectCalls...)
}

type grokUploadRecord struct {
	FromID      string
	Filename    string
	ContentType string
	Data        []byte
}

type grokIdemRecord struct {
	MessageID   int
	Fingerprint string
	ToID        string
	RoomID      string
}

type grokHubMock struct {
	t      *testing.T
	server *httptest.Server

	mu                    sync.Mutex
	peers                 []hub.Peer
	served                []hub.ServedPeer
	registerID            string
	conflictOnce          bool
	updateRequested       bool
	legacyNoIdempotency   bool
	idemRecords           map[string]grokIdemRecord
	duplicateReplays      int
	conflictRejects       int
	messages              []hub.Message
	repeatMessages        bool
	inboundAttachments    map[string][]byte
	registerPayloads      []map[string]any
	heartbeatPayloads     []map[string]any
	sendPayloads          []map[string]any
	sendFailFn            func(attempt int, body map[string]any) int
	sendFailAfterCommitFn func(attempt int, body map[string]any) int
	sendAfterCommitFn     func(attempt int, body map[string]any)
	sendAttempts          int
	activityPayloads      []map[string]any
	deliveredIDs          []int64
	uploads               []grokUploadRecord
	registerCount         int
	heartbeatCount        int
	pollCount             int
	unregisterCount       int
	listPeersCount        int
	nextUploadID          int
	unregisterRequested   chan struct{}
}

func newGrokHubMock(t *testing.T) *grokHubMock {
	t.Helper()
	m := &grokHubMock{
		t:                  t,
		registerID:         testGrokHostID,
		idemRecords:        map[string]grokIdemRecord{},
		inboundAttachments: map[string][]byte{},
		nextUploadID:       1,
		served: []hub.ServedPeer{{
			ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot",
		}},
		unregisterRequested: make(chan struct{}, 4),
	}
	m.server = httptest.NewServer(http.HandlerFunc(m.handle))
	t.Cleanup(m.server.Close)
	return m
}

func mockSendFingerprint(body map[string]any) string {
	canon := map[string]any{
		"from_id":     fmt.Sprint(body["from_id"]),
		"to_id":       fmt.Sprint(body["to_id"]),
		"room_id":     fmt.Sprint(body["room_id"]),
		"reply_to_id": fmt.Sprint(body["reply_to_id"]),
		"text":        fmt.Sprint(body["text"]),
		"attachments": body["attachments"],
		"proactive":   body["proactive"],
	}
	b, _ := json.Marshal(canon)
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

func decodeBodyMap(t *testing.T, r *http.Request) map[string]any {
	t.Helper()
	b, _ := io.ReadAll(r.Body)
	out := map[string]any{}
	if len(b) > 0 {
		if err := json.Unmarshal(b, &out); err != nil {
			t.Fatalf("decode %s body: %v (%s)", r.URL.Path, err, b)
		}
	}
	return out
}

func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	b, _ := json.Marshal(v)
	_, _ = w.Write(b)
}

func (m *grokHubMock) assertRegisterPID(body map[string]any) {
	raw, ok := body["pid"]
	if !ok {
		m.t.Errorf("register payload missing required pid: %v", body)
		return
	}
	pid, ok := raw.(float64)
	if !ok || math.Trunc(pid) != pid || pid != 0 {
		m.t.Errorf("register payload pid must be integer 0, got %#v", raw)
	}
}

func (m *grokHubMock) handle(w http.ResponseWriter, r *http.Request) {
	switch {
	case r.URL.Path == "/register":
		body := decodeBodyMap(m.t, r)
		m.assertRegisterPID(body)
		m.mu.Lock()
		m.registerCount++
		count := m.registerCount
		m.registerPayloads = append(m.registerPayloads, body)
		conflict := m.conflictOnce && count == 1
		id := m.registerID
		served := append([]hub.ServedPeer(nil), m.served...)
		sendIdem := !m.legacyNoIdempotency
		m.mu.Unlock()
		if conflict {
			w.WriteHeader(409)
			fmt.Fprint(w, `{"error":"logical name conflict"}`)
			return
		}
		resp := map[string]any{"id": id, "served_peers": served}
		if sendIdem {
			resp["send_idempotency"] = true
		}
		writeJSON(w, resp)
	case r.URL.Path == "/heartbeat":
		body := decodeBodyMap(m.t, r)
		m.mu.Lock()
		m.heartbeatCount++
		m.heartbeatPayloads = append(m.heartbeatPayloads, body)
		served := append([]hub.ServedPeer(nil), m.served...)
		update := m.updateRequested
		sendIdem := !m.legacyNoIdempotency
		m.mu.Unlock()
		resp := map[string]any{"ok": true, "served_peers": served, "update_requested": update}
		if sendIdem {
			resp["send_idempotency"] = true
		}
		writeJSON(w, resp)
	case r.URL.Path == "/list-peers":
		m.mu.Lock()
		m.listPeersCount++
		peers := append([]hub.Peer(nil), m.peers...)
		m.mu.Unlock()
		writeJSON(w, peers)
	case r.URL.Path == "/poll-messages":
		_ = decodeBodyMap(m.t, r)
		m.mu.Lock()
		m.pollCount++
		msgs := append([]hub.Message(nil), m.messages...)
		if !m.repeatMessages {
			m.messages = nil
		}
		m.mu.Unlock()
		writeJSON(w, map[string]any{"messages": msgs})
	case r.URL.Path == "/mark-message-delivered":
		body := decodeBodyMap(m.t, r)
		id := int64(0)
		switch v := body["id"].(type) {
		case float64:
			id = int64(v)
		}
		m.mu.Lock()
		m.deliveredIDs = append(m.deliveredIDs, id)
		m.mu.Unlock()
		writeJSON(w, map[string]any{"ok": true})
	case r.URL.Path == "/send-message":
		body := decodeBodyMap(m.t, r)
		m.mu.Lock()
		m.sendAttempts++
		attempt := m.sendAttempts
		failFn := m.sendFailFn
		failAfterCommitFn := m.sendFailAfterCommitFn
		afterCommitFn := m.sendAfterCommitFn
		legacy := m.legacyNoIdempotency
		m.mu.Unlock()
		if failFn != nil {
			if status := failFn(attempt, body); status >= 400 {
				w.WriteHeader(status)
				fmt.Fprintf(w, `{"error":"injected failure %d"}`, status)
				return
			}
		}
		rawKey, hasKey := body["idempotency_key"]
		idemKey := ""
		if !legacy && hasKey && rawKey != nil {
			s, ok := rawKey.(string)
			idemKey = strings.TrimSpace(s)
			if !ok || idemKey == "" || len(idemKey) > 128 {
				w.WriteHeader(http.StatusBadRequest)
				writeJSON(w, map[string]any{"ok": false, "error": "invalid_idempotency_key"})
				return
			}
		}
		var msgID int
		var duplicate bool
		var conflict bool
		fromID, _ := body["from_id"].(string)
		toID, _ := body["to_id"].(string)
		roomID, _ := body["room_id"].(string)
		fp := mockSendFingerprint(body)
		m.mu.Lock()
		if !legacy && idemKey != "" {
			storageKey := fromID + "\x00" + idemKey
			if existing, ok := m.idemRecords[storageKey]; ok {
				if existing.Fingerprint == fp {
					msgID = existing.MessageID
					toID = existing.ToID
					roomID = existing.RoomID
					duplicate = true
					m.duplicateReplays++
				} else {
					conflict = true
					m.conflictRejects++
				}
			} else {
				m.sendPayloads = append(m.sendPayloads, body)
				msgID = 900 + len(m.sendPayloads)
				m.idemRecords[storageKey] = grokIdemRecord{
					MessageID:   msgID,
					Fingerprint: fp,
					ToID:        toID,
					RoomID:      roomID,
				}
			}
		} else {
			m.sendPayloads = append(m.sendPayloads, body)
			msgID = 900 + len(m.sendPayloads)
		}
		m.mu.Unlock()
		if conflict {
			w.WriteHeader(http.StatusConflict)
			writeJSON(w, map[string]any{"ok": false, "error": "idempotency_key_conflict"})
			return
		}
		if afterCommitFn != nil {
			afterCommitFn(attempt, body)
		}
		if failAfterCommitFn != nil {
			if status := failAfterCommitFn(attempt, body); status >= 400 {
				w.WriteHeader(status)
				fmt.Fprintf(w, `{"error":"injected post-commit failure %d"}`, status)
				return
			}
		}
		if !legacy && idemKey != "" {
			writeJSON(w, map[string]any{
				"ok":                  true,
				"duplicate":           duplicate,
				"idempotency_applied": true,
				"message_id":          msgID,
				"to_id":               toID,
				"room_id":             roomID,
			})
			return
		}
		writeJSON(w, map[string]any{"ok": true, "id": msgID})
	case r.URL.Path == "/activity":
		body := decodeBodyMap(m.t, r)
		m.mu.Lock()
		m.activityPayloads = append(m.activityPayloads, body)
		m.mu.Unlock()
		writeJSON(w, map[string]any{"ok": true})
	case r.URL.Path == "/attachments" && r.Method == "POST":
		if err := r.ParseMultipartForm(32 << 20); err != nil {
			m.t.Fatalf("parse multipart: %v", err)
		}
		file, header, err := r.FormFile("file")
		if err != nil {
			m.t.Fatalf("multipart file missing: %v", err)
		}
		data, _ := io.ReadAll(file)
		_ = file.Close()
		m.mu.Lock()
		id := fmt.Sprintf("upload-%d", m.nextUploadID)
		m.nextUploadID++
		m.uploads = append(m.uploads, grokUploadRecord{
			FromID: r.FormValue("from_id"), Filename: header.Filename,
			ContentType: header.Header.Get("Content-Type"), Data: data,
		})
		m.mu.Unlock()
		writeJSON(w, map[string]any{"id": id})
	case strings.HasPrefix(r.URL.Path, "/attachments/") && r.Method == "GET":
		id := strings.TrimPrefix(r.URL.Path, "/attachments/")
		m.mu.Lock()
		data, ok := m.inboundAttachments[id]
		m.mu.Unlock()
		if !ok {
			w.WriteHeader(404)
			return
		}
		_, _ = w.Write(data)
	case r.URL.Path == "/unregister":
		m.mu.Lock()
		m.unregisterCount++
		m.mu.Unlock()
		m.unregisterRequested <- struct{}{}
		writeJSON(w, map[string]any{"ok": true})
	case r.URL.Path == "/events":
		w.WriteHeader(404)
	default:
		w.WriteHeader(404)
	}
}

func (m *grokHubMock) snapshot() (registers, heartbeats, unregisters int, sendPayloads []map[string]any, heartbeatPayloads []map[string]any, delivered []int64, uploads []grokUploadRecord) {
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.registerCount, m.heartbeatCount, m.unregisterCount,
		append([]map[string]any(nil), m.sendPayloads...),
		append([]map[string]any(nil), m.heartbeatPayloads...),
		append([]int64(nil), m.deliveredIDs...),
		append([]grokUploadRecord(nil), m.uploads...)
}

func (m *grokHubMock) setPeers(peers []hub.Peer) {
	m.mu.Lock()
	m.peers = append([]hub.Peer(nil), peers...)
	m.mu.Unlock()
}

func (m *grokHubMock) setMessages(repeat bool, msgs ...hub.Message) {
	m.mu.Lock()
	m.messages = append([]hub.Message(nil), msgs...)
	m.repeatMessages = repeat
	m.mu.Unlock()
}

func newGrokTestHost(t *testing.T, mock *grokHubMock, driver *fakeGrokDriver) *DynamicGrokBotHost {
	t.Helper()
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h.mu.Lock()
	h.state.PeerID = testGrokHostID
	h.state.HubSendIdempotency = !mock.legacyNoIdempotency
	h.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
	h.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h.lastAgentRefresh = time.Now()
	h.mu.Unlock()
	return h
}

func bodyAgents(t *testing.T, body map[string]any) []hub.AgentSpec {
	t.Helper()
	b, err := json.Marshal(body["agents"])
	if err != nil {
		t.Fatalf("marshal agents: %v", err)
	}
	var out []hub.AgentSpec
	if err := json.Unmarshal(b, &out); err != nil {
		t.Fatalf("unmarshal agents: %v (%v)", err, body["agents"])
	}
	return out
}

func TestGrokBridgeStateCompatibilityAndAtomicPermissions(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "bridge-state.json")
	seen := make([]int64, 0, 600)
	for i := 1; i <= 600; i++ {
		seen = append(seen, int64(i))
	}
	keys := make([]string, 0, 505)
	for i := 0; i < 505; i++ {
		keys = append(keys, fmt.Sprintf("t1s%d", i))
	}
	state := GrokBridgeState{
		Alias: "GrokBot", PeerID: testGrokHostID,
		Agents:         []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}},
		SeenMessageIDs: seen,
		HumanRoutes:    map[string]GrokHumanRoute{"Grok Bot": {ToID: "human", RoomID: "room", ReplyFromID: testGrokChildID, UpdatedAt: "2026-01-01T00:00:00Z"}},
		DeliveredKeys:  map[string][]string{"Grok Bot": keys},
		UpdatedAt:      "2026-01-01T00:00:00Z",
	}
	if err := saveGrokBridgeState(path, state); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(path)
	if err != nil {
		t.Fatal(err)
	}
	if info.Mode().Perm() != 0600 {
		t.Fatalf("bridge-state mode=%o", info.Mode().Perm())
	}
	loaded := loadGrokBridgeState(path, "GrokBot")
	if loaded.PeerID != testGrokHostID || loaded.Alias != "GrokBot" || loaded.HumanRoutes["Grok Bot"].ToID != "human" {
		t.Fatalf("loaded state=%+v", loaded)
	}
	if len(loaded.SeenMessageIDs) != 500 || loaded.SeenMessageIDs[0] != 101 || loaded.SeenMessageIDs[499] != 600 {
		t.Fatalf("seen cap/sort=%v len=%d", loaded.SeenMessageIDs[:3], len(loaded.SeenMessageIDs))
	}
	if got := loaded.DeliveredKeys["Grok Bot"]; len(got) != 500 || got[0] != "t1s5" || got[499] != "t1s504" {
		t.Fatalf("delivered key cap len=%d first=%v", len(got), got[:2])
	}
	var raw map[string]any
	b, _ := os.ReadFile(path)
	if err := json.Unmarshal(b, &raw); err != nil {
		t.Fatal(err)
	}
	for _, key := range []string{"alias", "peer_id", "agents", "seen_message_ids", "human_routes", "delivered_keys", "updated_at"} {
		if _, ok := raw[key]; !ok {
			t.Fatalf("bridge state missing python-compatible key %q: %v", key, raw)
		}
	}
}

func legacyMachinePeers() []hub.Peer {
	return []hub.Peer{
		{ID: testGrokHostID, Alias: "GrokBot", Kind: "openbot-host", Role: "grokbot"},
		{ID: testGrokChildID, Alias: "그록봇", HostID: testGrokHostID, AgentID: "grokbot:Grok Bot"},
	}
}

func TestRegisterAdoptsSavedHostAndPreservesLegacyChildWithoutDuplicateMint(t *testing.T) {
	mock := newGrokHubMock(t)
	mock.setPeers(legacyMachinePeers())
	dir := t.TempDir()
	state := GrokBridgeState{
		Alias: "GrokBot", PeerID: testGrokHostID,
		Agents: []hub.AgentSpec{{ID: "grokbot-Grok-Bot", Name: "Grok Bot"}},
	}
	if err := saveGrokBridgeState(filepath.Join(dir, "bridge-state.json"), state); err != nil {
		t.Fatal(err)
	}
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	driver := &fakeGrokDriver{bots: []hub.AgentSpec{{ID: "grokbot-Grok-Bot", Name: "Grok Bot"}}}
	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	if err := h.Register(context.Background()); err != nil {
		t.Fatal(err)
	}
	registers, heartbeats, unregisters, _, heartbeatPayloads, _, _ := mock.snapshot()
	if registers != 0 {
		t.Fatalf("saved host should be adopted by heartbeat without /register; registers=%d", registers)
	}
	if unregisters != 0 {
		t.Fatalf("unsafe /unregister path used %d times", unregisters)
	}
	if heartbeats == 0 {
		t.Fatal("no adoption heartbeat recorded")
	}
	agents := bodyAgents(t, heartbeatPayloads[0])
	if len(agents) != 1 || agents[0].ID != "grokbot:Grok Bot" || agents[0].Name != "Grok Bot" {
		t.Fatalf("first heartbeat agents minted/wrong: %+v", agents)
	}
	for _, hb := range heartbeatPayloads {
		for _, agent := range bodyAgents(t, hb) {
			if agent.ID == "grokbot-Grok-Bot" {
				t.Fatalf("duplicate mint candidate leaked into heartbeat: %+v", hb)
			}
		}
	}
	toID, botName, err := h.resolveTargetBot(context.Background(), testGrokChildID)
	if err != nil || toID != testGrokChildID || botName != "Grok Bot" {
		t.Fatalf("legacy child resolves to toID=%q bot=%q err=%v", toID, botName, err)
	}
	if got := h.AgentsSnapshot(); len(got) != 1 || got[0].ID != "grokbot:Grok Bot" {
		t.Fatalf("state agents=%+v", got)
	}
}

func TestRegister409AdoptsExistingHostWithoutUnregisterAndHeartbeatUsesLegacyID(t *testing.T) {
	mock := newGrokHubMock(t)
	mock.conflictOnce = true
	mock.setPeers(legacyMachinePeers())
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	driver := &fakeGrokDriver{bots: []hub.AgentSpec{{ID: "grokbot-Grok-Bot", Name: "Grok Bot"}}}
	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	if err := h.Register(context.Background()); err != nil {
		t.Fatal(err)
	}
	registers, heartbeats, unregisters, _, heartbeatPayloads, _, _ := mock.snapshot()
	if registers != 1 || heartbeats == 0 {
		t.Fatalf("register/heartbeat counts=%d/%d", registers, heartbeats)
	}
	if unregisters != 0 {
		t.Fatalf("409 adoption must not unregister existing host (count=%d)", unregisters)
	}
	agents := bodyAgents(t, heartbeatPayloads[0])
	if len(agents) != 1 || agents[0].ID != "grokbot:Grok Bot" {
		t.Fatalf("adoption heartbeat agents=%+v", agents)
	}
}

func TestPollOnceRoutesHumanMessageToLegacyChildAndDedupesRedelivery(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	msg := hub.Message{ID: 101, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "hello grok"}
	mock.setMessages(true, msg)
	handled, err := h.PollOnce(context.Background())
	if err != nil || handled != 1 {
		t.Fatalf("poll handled=%d err=%v", handled, err)
	}
	sends, _, _ := driver.counts()
	if sends != 1 {
		t.Fatalf("driver sends=%d", sends)
	}
	if driver.sendCalls[0].Prompt != "[Room: room-human]\nhello grok" {
		t.Fatalf("prompt=%q", driver.sendCalls[0].Prompt)
	}
	_, _, _, sendPayloads, _, delivered, _ := mock.snapshot()
	if len(sendPayloads) != 1 {
		t.Fatalf("send payloads=%v", sendPayloads)
	}
	got := sendPayloads[0]
	if got["from_id"] != testGrokChildID || got["to_id"] != "human-1" || got["room_id"] != "room-human" || got["text"] != "answer" || got["reply_to_id"] != float64(101) {
		t.Fatalf("send payload=%v", got)
	}
	if len(delivered) != 1 || delivered[0] != 101 {
		t.Fatalf("delivered ids=%v", delivered)
	}

	handled, err = h.PollOnce(context.Background())
	if err != nil || handled != 0 {
		t.Fatalf("redelivered poll handled=%d err=%v", handled, err)
	}
	sends, _, _ = driver.counts()
	if sends != 1 {
		t.Fatalf("duplicate delivery reached driver %d times", sends)
	}
	_, _, _, _, _, delivered, _ = mock.snapshot()
	if len(delivered) != 2 || delivered[1] != 101 {
		t.Fatalf("duplicate redelivery was not marked delivered cleanly: %v", delivered)
	}
}

func TestReactionOnlyAckHumanEchoVersusBotDMSilent(t *testing.T) {
	t.Run("human direct gets emoji text", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{sendResult: &GrokSendResult{Text: "👍", IsReactionOnly: true}}
		h := newGrokTestHost(t, mock, driver)
		h.processMessage(context.Background(), hub.Message{ID: 201, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "nice"})
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 || sends[0]["text"] != "👍" {
			t.Fatalf("human reaction sends=%v", sends)
		}
	})

	t.Run("bot DM reaction closes silently", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.setPeers([]hub.Peer{{ID: "human-1", Role: "human", Alias: "human"}})
		driver := &fakeGrokDriver{sendResult: &GrokSendResult{Text: "👍", IsReactionOnly: true}}
		h := newGrokTestHost(t, mock, driver)
		h.processMessage(context.Background(), hub.Message{ID: 202, FromID: "otherbot-reaction-test", FromKind: "openbot", ToID: testGrokChildID, RoomID: "peer:otherbot-reaction-test", Text: "ack please"})
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 0 {
			t.Fatalf("bot-DM reaction-only ack echoed to owner: %v", sends)
		}
		if len(driver.sendCalls) != 1 || !strings.Contains(driver.sendCalls[0].Prompt, "[발신:") || !strings.Contains(driver.sendCalls[0].Prompt, "이 대화창의 답장은") {
			t.Fatalf("bot prompt missing Korean envelope: %+v", driver.sendCalls)
		}
	})
}

func TestInterruptCommandSelectsBotClicksStopAndRepliesWithoutInvokingGrok(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	mock.setMessages(false, hub.Message{ID: 301, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "/stop"})
	handled, err := h.PollOnce(context.Background())
	if err != nil || handled != 1 {
		t.Fatalf("handled=%d err=%v", handled, err)
	}
	sends, interrupts, selects := driver.counts()
	if sends != 0 || interrupts != 1 || len(selects) != 1 || selects[0] != "Grok Bot" {
		t.Fatalf("driver sends=%d interrupts=%d selects=%v", sends, interrupts, selects)
	}
	_, _, _, payloads, _, _, _ := mock.snapshot()
	if len(payloads) != 1 || payloads[0]["text"] != "⏹ [Grok Bot] 현재 작업을 중단했습니다." || payloads[0]["reply_to_id"] != float64(301) {
		t.Fatalf("interrupt reply payloads=%v", payloads)
	}
}

func TestIncomingAttachmentsAreDownloadedAndPassedAsLocalFiles(t *testing.T) {
	mock := newGrokHubMock(t)
	mock.inboundAttachments["att-in"] = []byte("attachment body")
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	h.processMessage(context.Background(), hub.Message{
		ID: 401, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "read this",
		Attachments: []hub.Attachment{{ID: "att-in", Name: "note.txt", Mime: "text/plain", Size: 15}},
	})
	if len(driver.sendCalls) != 1 {
		t.Fatalf("send calls=%+v", driver.sendCalls)
	}
	call := driver.sendCalls[0]
	if len(call.FilePaths) != 1 {
		t.Fatalf("file paths=%v", call.FilePaths)
	}
	b, err := os.ReadFile(call.FilePaths[0])
	if err != nil || string(b) != "attachment body" {
		t.Fatalf("downloaded file=%q err=%v", b, err)
	}
	if !strings.Contains(call.Prompt, "[첨부파일]") || !strings.Contains(call.Prompt, call.FilePaths[0]) {
		t.Fatalf("prompt missing attachment section/path: %q", call.Prompt)
	}
}

func TestOutboundMediaUploadPostsExplicitFromIDAndSendMessageReferencesAttachment(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{
		sendResult: &GrokSendResult{Text: "image ready", Media: []GrokMedia{{Kind: "image", Src: "data:image/png;base64,AAA"}}},
		fetchFn: func(ctx context.Context, src, fallbackKind string) ([]byte, string, string, error) {
			return []byte("png-bytes"), "out.png", "image/png", nil
		},
	}
	h := newGrokTestHost(t, mock, driver)
	h.processMessage(context.Background(), hub.Message{ID: 501, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "make image"})
	_, _, _, sends, _, _, uploads := mock.snapshot()
	if len(uploads) != 1 {
		t.Fatalf("uploads=%+v", uploads)
	}
	up := uploads[0]
	if up.FromID != testGrokChildID || up.Filename != "out.png" || up.ContentType != "image/png" || string(up.Data) != "png-bytes" {
		t.Fatalf("upload=%+v", up)
	}
	if len(sends) != 1 {
		t.Fatalf("sends=%v", sends)
	}
	atts, _ := sends[0]["attachments"].([]any)
	if len(atts) != 1 || atts[0] != "upload-1" || sends[0]["from_id"] != testGrokChildID {
		t.Fatalf("send attachments payload=%v", sends[0])
	}
}

func TestBotPeerDMUsesRememberedHumanOwnerRouteAndAntiLoopSuppressesDuplicate(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	h.processMessage(context.Background(), hub.Message{ID: 601, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "first human"})
	uniqueBot := "owner-route-bot-test"
	botText := "ordinary status update for owner routing test"
	h.processMessage(context.Background(), hub.Message{ID: 602, FromID: uniqueBot, FromKind: "openbot", ToID: testGrokChildID, RoomID: "peer:" + uniqueBot, Text: botText})
	h.processMessage(context.Background(), hub.Message{ID: 603, FromID: uniqueBot, FromKind: "openbot", ToID: testGrokChildID, RoomID: "peer:" + uniqueBot, Text: botText})
	sends, _, _ := driver.counts()
	if sends != 2 {
		t.Fatalf("duplicate bot DM reached driver; sends=%d", sends)
	}
	_, _, _, payloads, _, _, _ := mock.snapshot()
	if len(payloads) != 2 {
		t.Fatalf("send payloads=%v", payloads)
	}
	owner := payloads[1]
	if owner["to_id"] != "human-1" || owner["room_id"] != "room-human" {
		t.Fatalf("owner route payload=%v", owner)
	}
	if _, exists := owner["reply_to_id"]; exists {
		t.Fatalf("bot owner forward must not thread back into peer loop: %v", owner)
	}
	h.mu.RLock()
	route := h.state.HumanRoutes["Grok Bot"]
	h.mu.RUnlock()
	if route.ToID != "human-1" || route.RoomID != "room-human" || route.ReplyFromID != testGrokChildID {
		t.Fatalf("persisted human route=%+v", route)
	}
}

func TestPeerUpdateRequestedEventTriggersCallbackAndWake(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	updated := make(chan struct{}, 1)
	h.UpdateRequest = func() { updated <- struct{}{} }
	if !h.handleEvent(hub.Event{Name: "peer_update_requested"}) {
		t.Fatal("peer_update_requested should not terminate host")
	}
	select {
	case <-updated:
	case <-time.After(time.Second):
		t.Fatal("update callback did not fire")
	}
	select {
	case <-h.wakeCh:
	case <-time.After(time.Second):
		t.Fatal("peer_update_requested did not wake host")
	}
}

func TestSeedActiveBotAndFollowupDeliverLateRowOnce(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	driver.snapshotRows = []GrokAssistantRow{{Key: "t8s0", Text: "existing", Idx: 0}}
	h.SeedActiveBot(context.Background())
	h.mu.RLock()
	seeded := append([]string(nil), h.state.DeliveredKeys["Grok Bot"]...)
	h.mu.RUnlock()
	if len(seeded) != 1 || seeded[0] != "t8s0" {
		t.Fatalf("seeded keys=%v", seeded)
	}

	h.rememberHumanRoute("Grok Bot", "human-1", "room-human", testGrokChildID)
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "t8s0", Text: "existing", Idx: 0},
		{Key: "t8s1", Text: "late answer", Idx: 1},
	}
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("first followup pass sent=%d before stability", sent)
	}
	time.Sleep(15 * time.Millisecond)
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("second followup pass sent=%d", sent)
	}
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("followup redelivered on third pass sent=%d", sent)
	}
	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 1 || sends[0]["text"] != "late answer" || sends[0]["to_id"] != "human-1" || sends[0]["room_id"] != "room-human" || sends[0]["from_id"] != testGrokChildID {
		t.Fatalf("followup sends=%v", sends)
	}
}

func TestRunHeartbeatContinuesWhileSendAndWaitBlocks(t *testing.T) {
	mock := newGrokHubMock(t)
	mock.setPeers(legacyMachinePeers())
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	block := make(chan struct{})
	driver := &fakeGrokDriver{
		bots:        []hub.AgentSpec{{ID: "grokbot-Grok-Bot", Name: "Grok Bot"}},
		sendBlock:   block,
		sendStarted: make(chan struct{}, 1),
	}
	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	mock.setMessages(false, hub.Message{ID: 701, FromID: "human-1", FromKind: "human", ToID: testGrokChildID, RoomID: "room-human", Text: "slow turn"})
	ctx, cancel := context.WithCancel(context.Background())
	var releaseOnce sync.Once
	release := func() { releaseOnce.Do(func() { close(block) }) }
	defer cancel()
	defer release()
	done := make(chan error, 1)
	go func() { done <- h.Run(ctx, 25*time.Millisecond, 10*time.Millisecond) }()
	select {
	case <-driver.sendStarted:
	case <-time.After(2 * time.Second):
		t.Fatal("blocking SendAndWait did not start")
	}
	_, baselineHeartbeats, _, _, _, _, _ := mock.snapshot()
	wantHeartbeats := baselineHeartbeats + 2
	deadline := time.Now().Add(2 * time.Second)
	for {
		_, heartbeats, _, _, _, _, _ := mock.snapshot()
		if heartbeats >= wantHeartbeats {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("heartbeats starved while SendAndWait blocked: baseline=%d current=%d", baselineHeartbeats, heartbeats)
		}
		time.Sleep(5 * time.Millisecond)
	}
	release()
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("run error=%v", err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("run did not stop")
	}
}

func TestRunRegistersPollsAndUnregistersOnShutdown(t *testing.T) {
	mock := newGrokHubMock(t)
	mock.setPeers(legacyMachinePeers())
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	driver := &fakeGrokDriver{bots: []hub.AgentSpec{{ID: "grokbot-Grok-Bot", Name: "Grok Bot"}}}
	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan error, 1)
	go func() { done <- h.Run(ctx, 20*time.Millisecond, 20*time.Millisecond) }()
	deadline := time.Now().Add(2 * time.Second)
	for {
		if h.PeerID() != "" {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("host did not register")
		}
		time.Sleep(10 * time.Millisecond)
	}
	cancel()
	select {
	case err := <-done:
		if err != nil {
			t.Fatalf("run error=%v", err)
		}
	case <-time.After(2 * time.Second):
		t.Fatal("run did not stop")
	}
	_, _, unregisters, _, _, _, _ := mock.snapshot()
	if unregisters != 1 {
		t.Fatalf("unregister count=%d", unregisters)
	}
	driver.mu.Lock()
	closed := driver.closed
	driver.mu.Unlock()
	if !closed {
		t.Fatal("driver was not closed on shutdown")
	}
}

func TestBotPeerDMGroupLeakGuardAndPeerOriginRouting(t *testing.T) {
	mock := newGrokHubMock(t)
	mock.setPeers([]hub.Peer{
		{ID: "human-ceo", Alias: "CEO", Role: "human", Kind: "human"},
		{ID: "peer-mac", Alias: "맥대표", Kind: "openbot"},
		{ID: "peer-win", Alias: "윈대표", Kind: "openbot"},
		{ID: "peer-in", Alias: "인대표", Kind: "openbot"},
		{ID: "peer-hunter", Alias: "헌터", Kind: "openbot"},
	})
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	now := time.Date(2026, 12, 11, 9, 0, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }

	// 1. CEO delegates to 맥대표 in task:3 -> binds PeerOriginRoutes[Grok Bot][peer-mac] = task:3.
	h.processMessage(context.Background(), hub.Message{
		ID: 1001, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:3", Text: "맥대표에게 peers-bridge 홍보 초안 요청해",
	})

	// 2. CEO delegates in task:5 without naming 윈대표, but Grok's reply mentions 윈대표 -> binds peer-win -> task:5.
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "윈대표에게 업무 배부 전달했습니다.", DeliveredKeys: []string{"t2s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 1002, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:5", Text: "업무 배부 진행해줘",
	})

	// 3. CEO later talks in grp:hackathon-merry-shipmas-2026 and mentions 인대표 -> HumanRoutes overwrites to grp:*,
	//    peer-in binds to grp:hackathon-merry-shipmas-2026, while peer-mac/peer-win retain task:3/task:5.
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "인대표와 상의하겠습니다.", DeliveredKeys: []string{"t3s1"}}
	driver.mu.Unlock()
	now = now.Add(2 * time.Minute)
	h.processMessage(context.Background(), hub.Message{
		ID: 1003, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
		RoomID: "grp:hackathon-merry-shipmas-2026", Text: "인대표 하고 상의해",
	})

	// 4a. Unrelated peer-hunter sends peer:* DM while HumanRoutes is grp:* -> MUST NOT leak into grp:*, routes to direct:<childID>.
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "헌터 보고 요약", DeliveredKeys: []string{"t4s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 1004, FromID: "peer-hunter", FromKind: "openbot", ToID: testGrokChildID,
		RoomID: "peer:peer-hunter", Text: "헌터 리서치 결과 보고드립니다 unique-hunter-1",
	})

	// 4b. peer-mac sends peer:* DM -> MUST route back to task:3 despite CEO later chatting in grp:hackathon!
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "맥대표 홍보 보고 요약", DeliveredKeys: []string{"t5s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 1005, FromID: "peer-mac", FromKind: "openbot", ToID: testGrokChildID,
		RoomID: "peer:peer-mac", Text: "홍보안 초안 완료 unique-mac-1",
	})

	// 4c. peer-win sends peer:* DM -> MUST route back to task:5 (bound via Grok reply text)!
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "윈대표 배부 보고 요약", DeliveredKeys: []string{"t6s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 1006, FromID: "peer-win", FromKind: "openbot", ToID: testGrokChildID,
		RoomID: "peer:peer-win", Text: "업무 배부 완료 unique-win-1",
	})

	// 4d. peer-in sends peer:* DM -> intentionally delegated in grp:hackathon -> returns to grp:hackathon!
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "인대표 회신 요약", DeliveredKeys: []string{"t7s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 1007, FromID: "peer-in", FromKind: "openbot", ToID: testGrokChildID,
		RoomID: "peer:peer-in", Text: "해커톤 의견 전달합니다 unique-in-1",
	})

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 7 {
		t.Fatalf("expected 7 sends, got %d: %v", len(sends), sends)
	}
	if sends[3]["to_id"] != "human-ceo" || sends[3]["room_id"] != "direct:"+testGrokChildID {
		t.Fatalf("unrelated peer-hunter leaked or misrouted: %v", sends[3])
	}
	if sends[4]["to_id"] != "human-ceo" || sends[4]["room_id"] != "task:3" {
		t.Fatalf("peer-mac report did not return to task:3: %v", sends[4])
	}
	if sends[5]["to_id"] != "human-ceo" || sends[5]["room_id"] != "task:5" {
		t.Fatalf("peer-win report did not return to task:5: %v", sends[5])
	}
	if sends[6]["to_id"] != "human-ceo" || sends[6]["room_id"] != "grp:hackathon-merry-shipmas-2026" {
		t.Fatalf("intentional group delegation peer-in did not return to grp:hackathon: %v", sends[6])
	}
}

func TestBotPeerDMTaskRoomFreshnessWindow(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	now := time.Date(2026, 12, 11, 10, 0, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }

	// CEO sends a message in task:9 without mentioning any peer.
	h.processMessage(context.Background(), hub.Message{
		ID: 1101, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:9", Text: "잠시 대기해줘",
	})

	// Within 10m -> unbound botDM routes to task:9.
	now = now.Add(5 * time.Minute)
	h.processMessage(context.Background(), hub.Message{
		ID: 1102, FromID: "unbound-bot-a", FromKind: "openbot", ToID: testGrokChildID,
		RoomID: "peer:unbound-bot-a", Text: "fresh topic update unique-topic-fresh",
	})

	// After >10m -> unbound botDM conservatively routes to direct:<childID>.
	now = now.Add(10 * time.Minute)
	h.processMessage(context.Background(), hub.Message{
		ID: 1103, FromID: "unbound-bot-b", FromKind: "openbot", ToID: testGrokChildID,
		RoomID: "peer:unbound-bot-b", Text: "stale topic update unique-topic-stale",
	})

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 3 {
		t.Fatalf("expected 3 sends, got %d: %v", len(sends), sends)
	}
	if sends[1]["room_id"] != "task:9" {
		t.Fatalf("fresh task:* route expected task:9, got %v", sends[1])
	}
	if sends[2]["room_id"] != "direct:"+testGrokChildID || sends[2]["to_id"] != "human-ceo" {
		t.Fatalf("stale task:* route expected direct:%s, got %v", testGrokChildID, sends[2])
	}
}

func TestPeerOriginRoutesPersistenceBackcompatAnd24hTTLExpiration(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "bridge-state.json")

	// 1. Backwards compatibility: load legacy bridge-state.json without peer_origin_routes key.
	legacyJSON := `{"alias":"GrokBot","peer_id":"8n7u05s5","agents":[],"seen_message_ids":[1],"human_routes":{"Grok Bot":{"to_id":"human-ceo","room_id":"task:3","reply_from_id":"70gey445","updated_at":"2026-12-11T08:00:00Z"}},"delivered_keys":{},"updated_at":"2026-12-11T08:00:00Z"}`
	if err := os.WriteFile(path, []byte(legacyJSON), 0600); err != nil {
		t.Fatal(err)
	}
	loadedLegacy := loadGrokBridgeState(path, "GrokBot")
	if loadedLegacy.PeerOriginRoutes == nil {
		t.Fatal("legacy load must initialize non-nil PeerOriginRoutes map")
	}
	if loadedLegacy.HumanRoutes["Grok Bot"].RoomID != "task:3" {
		t.Fatalf("legacy human route lost: %+v", loadedLegacy.HumanRoutes)
	}

	// 2. Persist PeerOriginRoutes via host and reload cleanly from bridge-state.json.
	mock := newGrokHubMock(t)
	mock.setPeers([]hub.Peer{{ID: "human-fresh", Role: "human", Alias: "FreshCEO"}})
	driver := &fakeGrokDriver{}
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	now := time.Date(2026, 12, 11, 12, 0, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }
	h.mu.Lock()
	h.state.PeerID = testGrokHostID
	h.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h.mu.Unlock()

	h.rememberHumanRoute("Grok Bot", "human-old", "room-old", testGrokChildID)
	h.rememberPeerOriginRoute("Grok Bot", "peer-mac", GrokHumanRoute{
		ToID: "human-old", RoomID: "task:3", ReplyFromID: testGrokChildID,
		UpdatedAt: now.Format(time.RFC3339),
	})
	if err := h.saveState(); err != nil {
		t.Fatal(err)
	}

	// Reload into a brand-new host instance from the same state dir.
	h2 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h2.nowFn = func() time.Time { return now }
	h2.mu.Lock()
	h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h2.mu.Unlock()

	// Within 24h TTL (at +23h): PeerOriginRoutes and HumanRoutes both valid.
	now = now.Add(23 * time.Hour)
	toID, roomID := h2.resolveBotDMRoute(context.Background(), "Grok Bot", "peer-mac", testGrokChildID)
	if toID != "human-old" || roomID != "task:3" {
		t.Fatalf("persisted peer origin within 24h failed: to=%q room=%q", toID, roomID)
	}
	hTo, hRoom := h2.resolveHumanRoute(context.Background(), "Grok Bot", testGrokChildID)
	if hTo != "human-old" || hRoom != "room-old" {
		t.Fatalf("persisted human route within 24h failed: to=%q room=%q", hTo, hRoom)
	}

	// Past 24h TTL (at +25h): both PeerOriginRoutes and HumanRoutes expire; falls back to fresh human peer + direct:<childID>.
	now = now.Add(2 * time.Hour)
	toID, roomID = h2.resolveBotDMRoute(context.Background(), "Grok Bot", "peer-mac", testGrokChildID)
	if toID != "human-fresh" || roomID != "direct:"+testGrokChildID {
		t.Fatalf("expired routes (>24h) did not fall back cleanly: to=%q room=%q", toID, roomID)
	}

	// Empty UpdatedAt on HumanRoutes is also treated as unset/expired.
	h2.mu.Lock()
	h2.state.HumanRoutes["Grok Bot"] = GrokHumanRoute{ToID: "stale-no-ts", RoomID: "room-stale", ReplyFromID: testGrokChildID, UpdatedAt: ""}
	h2.mu.Unlock()
	hTo, hRoom = h2.resolveHumanRoute(context.Background(), "Grok Bot", testGrokChildID)
	if hTo != "human-fresh" || hRoom != "direct:"+testGrokChildID {
		t.Fatalf("empty UpdatedAt route was not treated as unset: to=%q room=%q", hTo, hRoom)
	}
}

func TestPollFollowupsNoSilentDropWhenNoHumanRouteAndNoStaleGroupLeak(t *testing.T) {
	t.Run("does not mark deliveredKeys when toID is empty and retries once route appears", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)
		now := time.Date(2026, 12, 11, 14, 0, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		driver.snapshotRows = []GrokAssistantRow{{Key: "t9s0", Text: "seed", Idx: 0}}
		h.SeedActiveBot(context.Background())

		// New followup row appears while NO human route and NO human peer exist.
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t9s0", Text: "seed", Idx: 0},
			{Key: "t9s1", Text: "important async result", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("initial stability poll sent=%d", sent)
		}
		now = now.Add(20 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("poll without human route should send 0, got %d", sent)
		}

		// Verify t9s1 was NOT marked delivered!
		h.mu.RLock()
		keys := append([]string(nil), h.state.DeliveredKeys["Grok Bot"]...)
		h.mu.RUnlock()
		for _, k := range keys {
			if k == "t9s1" {
				t.Fatalf("t9s1 was silently marked delivered when toID was empty: %v", keys)
			}
		}

		// Once a human route becomes available, next PollFollowups delivers t9s1 cleanly.
		h.rememberHumanRoute("Grok Bot", "human-1", "direct:"+testGrokChildID, testGrokChildID)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("retry after human route appeared sent=%d, want 1", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 || sends[0]["text"] != "important async result" || sends[0]["to_id"] != "human-1" {
			t.Fatalf("retried followup sends=%v", sends)
		}
	})

	t.Run("group-leak guard redirects stale grp:* followup to direct:<botPeerID> while allowing fresh grp:*", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)
		now := time.Date(2026, 12, 11, 15, 0, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		driver.snapshotRows = []GrokAssistantRow{{Key: "t10s0", Text: "seed", Idx: 0}}
		h.SeedActiveBot(context.Background())

		// Human sends a message in grp:hackathon at T=0.
		h.recordHumanTurn("Grok Bot", "human-ceo", "grp:hackathon", testGrokChildID)

		// Fresh followup at T=2m -> allowed into grp:hackathon.
		now = now.Add(2 * time.Minute)
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t10s0", Text: "seed", Idx: 0},
			{Key: "t10s1", Text: "fresh group followup", Idx: 1},
		}
		_ = h.PollFollowups(context.Background(), 10*time.Millisecond)
		now = now.Add(20 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("fresh group followup sent=%d, want 1", sent)
		}

		// Stale followup at T=15m (>10m after last human turn in grp:hackathon) -> redirected to direct:<childID>.
		now = now.Add(13 * time.Minute)
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t10s0", Text: "seed", Idx: 0},
			{Key: "t10s1", Text: "fresh group followup", Idx: 1},
			{Key: "t10s2", Text: "late routine report", Idx: 2},
		}
		_ = h.PollFollowups(context.Background(), 10*time.Millisecond)
		now = now.Add(20 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("stale group followup sent=%d, want 1", sent)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 2 {
			t.Fatalf("expected 2 followup sends, got %d: %v", len(sends), sends)
		}
		if sends[0]["room_id"] != "grp:hackathon" {
			t.Fatalf("fresh group followup room=%v, want grp:hackathon", sends[0]["room_id"])
		}
		if sends[1]["room_id"] != "direct:"+testGrokChildID || sends[1]["to_id"] != "human-ceo" {
			t.Fatalf("stale group followup leaked into grp:*: %v", sends[1])
		}
	})
}

func TestResolveTargetBotAndResolvePeerForBotRejectUnsafeFallbacks(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)

	// 1. Unknown explicit child toID MUST return an error (NOT fall back to host PeerID or "Grok Bot").
	pid, botName, err := h.resolveTargetBot(context.Background(), "unknown-child-999")
	if err == nil || pid != "" || botName != "" {
		t.Fatalf("unknown explicit child should error, got pid=%q bot=%q err=%v", pid, botName, err)
	}

	// processMessage must ignore unknown explicit child without invoking driver or sending under host ID.
	h.processMessage(context.Background(), hub.Message{
		ID: 1201, FromID: "human-1", FromKind: "human", ToID: "unknown-child-999",
		RoomID: "direct:unknown-child-999", Text: "hello stranger",
	})
	sendsCount, _, _ := driver.counts()
	_, _, _, sendPayloads, _, _, _ := mock.snapshot()
	if sendsCount != 0 || len(sendPayloads) != 0 {
		t.Fatalf("unknown explicit child triggered driver=%d or hub sends=%v", sendsCount, sendPayloads)
	}

	// 2. Host-addressed (toID == "" or toID == hostID) with single served child preserves legacy compatibility.
	pid, botName, err = h.resolveTargetBot(context.Background(), testGrokHostID)
	if err != nil || pid != testGrokChildID || botName != "Grok Bot" {
		t.Fatalf("single-bot host-addressed failed: pid=%q bot=%q err=%v", pid, botName, err)
	}
	pid, botName, err = h.resolveTargetBot(context.Background(), "")
	if err != nil || pid != testGrokChildID || botName != "Grok Bot" {
		t.Fatalf("single-bot empty toID failed: pid=%q bot=%q err=%v", pid, botName, err)
	}

	// 3. Multi-bot host: host-addressed MUST error (no arbitrary child/host fallback),
	//    and resolvePeerForBot MUST return "" on unmatched name (never h.PeerID()).
	h.mu.Lock()
	h.state.Agents = []hub.AgentSpec{
		{ID: "grokbot:Grok Bot", Name: "Grok Bot"},
		{ID: "grokbot-chief", Name: "비서실장"},
	}
	h.served["child-chief"] = hub.ServedPeer{ID: "child-chief", Alias: "비서실장", AgentID: "grokbot-chief"}
	h.mu.Unlock()

	if pid, botName, err = h.resolveTargetBot(context.Background(), testGrokHostID); err == nil {
		t.Fatalf("multi-bot host-addressed should fail, got pid=%q bot=%q", pid, botName)
	}
	if got := h.resolvePeerForBot("비서실장"); got != "child-chief" {
		t.Fatalf("matched bot resolvePeerForBot=%q, want child-chief", got)
	}
	if got := h.resolvePeerForBot("없는봇"); got != "" {
		t.Fatalf("unmatched bot on multi-bot host fell back to %q instead of empty", got)
	}
}

func TestFindExistingHostByAliasStrictKindAndAmbiguityGuard(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)
	h.mu.Lock()
	h.state.PeerID = ""
	h.mu.Unlock()

	// 1. Must NOT adopt kind=="openbot" child peer or kind=="" peer.
	mock.setPeers([]hub.Peer{
		{ID: "child-1", Alias: "GrokBot", Kind: "openbot"},
		{ID: "blank-kind", Alias: "GrokBot", Kind: ""},
	})
	if got := h.findExistingHostByAlias(context.Background()); got != "" {
		t.Fatalf("must not adopt non-openbot-host peer, got %q", got)
	}

	// 2. Single matching openbot-host is adopted.
	mock.setPeers([]hub.Peer{
		{ID: "child-1", Alias: "GrokBot", Kind: "openbot"},
		{ID: "host-a", Alias: "GrokBot", Kind: "openbot-host"},
	})
	if got := h.findExistingHostByAlias(context.Background()); got != "host-a" {
		t.Fatalf("expected sole openbot-host host-a, got %q", got)
	}

	// 3. Multiple openbot-hosts with same alias and no saved ID -> refuse ambiguous adoption.
	mock.setPeers([]hub.Peer{
		{ID: "host-a", Alias: "GrokBot", Kind: "openbot-host"},
		{ID: "host-b", Alias: "GrokBot", Kind: "openbot-host"},
	})
	if got := h.findExistingHostByAlias(context.Background()); got != "" {
		t.Fatalf("ambiguous openbot-hosts must be refused, got %q", got)
	}

	// 4. Multiple openbot-hosts with same alias, one matches saved ID -> prefer saved ID.
	h.mu.Lock()
	h.state.PeerID = "host-b"
	h.mu.Unlock()
	if got := h.findExistingHostByAlias(context.Background()); got != "host-b" {
		t.Fatalf("expected saved host-b on disambiguation, got %q", got)
	}
}

func TestDynamicGrokBotHostRoomContextIsolationAndFailureGuard(t *testing.T) {
	t.Run("first empty room normalized to direct emits no switch banner and same room stays clean", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)

		// First message has empty RoomID -> normalized to direct:<childID>, prevRoom == "" -> NO switch banner!
		h.processMessage(context.Background(), hub.Message{
			ID: 2001, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "", Text: "first dm",
		})
		// Second message uses explicit direct:<childID> -> same room -> NO switch banner!
		h.processMessage(context.Background(), hub.Message{
			ID: 2002, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "direct:" + testGrokChildID, Text: "second dm",
		})
		// Third message switches to task:3 -> emits direct:<childID> -> task:3 banner!
		h.processMessage(context.Background(), hub.Message{
			ID: 2003, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:3", Text: "start task 3",
		})
		// Fourth message stays in task:3 -> NO switch banner!
		h.processMessage(context.Background(), hub.Message{
			ID: 2004, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:3", Text: "continue task 3",
		})

		driver.mu.Lock()
		calls := append([]fakeGrokSendCall(nil), driver.sendCalls...)
		driver.mu.Unlock()
		if len(calls) != 4 {
			t.Fatalf("expected 4 calls, got %d", len(calls))
		}
		if strings.Contains(calls[0].Prompt, "[ROOM SWITCH:") || !strings.Contains(calls[0].Prompt, "[Room: direct:"+testGrokChildID+"] (1:1 DM)") {
			t.Fatalf("first normalized empty-room prompt wrong:\n%s", calls[0].Prompt)
		}
		if strings.Contains(calls[1].Prompt, "[ROOM SWITCH:") || !strings.Contains(calls[1].Prompt, "[Room: direct:"+testGrokChildID+"] (1:1 DM)") {
			t.Fatalf("same-room direct prompt wrong:\n%s", calls[1].Prompt)
		}
		if !strings.Contains(calls[2].Prompt, "[ROOM SWITCH: 이전 방(direct:"+testGrokChildID+") → 현재 방(task:3 · Task Topic Room)") || !strings.Contains(calls[2].Prompt, "[Room: task:3] (Task Topic Room)") {
			t.Fatalf("direct->task:3 switch prompt wrong:\n%s", calls[2].Prompt)
		}
		if strings.Contains(calls[3].Prompt, "[ROOM SWITCH:") || !strings.Contains(calls[3].Prompt, "[Room: task:3] (Task Topic Room)") {
			t.Fatalf("same-room task:3 prompt wrong:\n%s", calls[3].Prompt)
		}
	})

	t.Run("failed SendAndWait does not update lastRoomByBot and multi-bot isolation holds", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)
		h.mu.Lock()
		h.state.Agents = []hub.AgentSpec{
			{ID: "grokbot:Grok Bot", Name: "Grok Bot"},
			{ID: "grokbot-chief", Name: "비서실장"},
		}
		h.served["child-chief"] = hub.ServedPeer{ID: "child-chief", Alias: "비서실장", AgentID: "grokbot-chief"}
		h.mu.Unlock()

		// 1. Grok Bot first turn in task:3 succeeds.
		h.processMessage(context.Background(), hub.Message{
			ID: 2101, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:3", Text: "task 3 init",
		})
		// 2. Grok Bot switches to grp:hackathon, but SendAndWait FAILS -> lastRoomByBot["grok bot"] MUST remain task:3!
		driver.mu.Lock()
		driver.sendErr = errors.New("cdp timeout")
		driver.mu.Unlock()
		h.processMessage(context.Background(), hub.Message{
			ID: 2102, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "grp:hackathon", Text: "failed group turn",
		})
		driver.mu.Lock()
		driver.sendErr = nil
		driver.mu.Unlock()
		// 3. Grok Bot next turn is back in task:3 -> MUST NOT emit a false grp:hackathon->task:3 switch banner!
		h.processMessage(context.Background(), hub.Message{
			ID: 2103, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:3", Text: "still task 3",
		})
		// 4. Retry Grok Bot switch to grp:hackathon succeeds -> gets task:3 -> grp:hackathon switch banner!
		h.processMessage(context.Background(), hub.Message{
			ID: 2104, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "grp:hackathon", Text: "group turn retry",
		})
		// 5. Second bot 비서실장 receives its first turn in task:9 -> MUST NOT inherit Grok Bot's grp:hackathon!
		h.processMessage(context.Background(), hub.Message{
			ID: 2105, FromID: "human-ceo", FromKind: "human", ToID: "child-chief",
			RoomID: "task:9", Text: "chief task 9",
		})

		driver.mu.Lock()
		calls := append([]fakeGrokSendCall(nil), driver.sendCalls...)
		driver.mu.Unlock()
		if len(calls) != 5 {
			t.Fatalf("expected 5 calls, got %d", len(calls))
		}
		if strings.Contains(calls[0].Prompt, "[ROOM SWITCH:") {
			t.Fatalf("call 0 should not emit switch banner:\n%s", calls[0].Prompt)
		}
		if strings.Contains(calls[2].Prompt, "[ROOM SWITCH:") {
			t.Fatalf("call 2 fabricated false switch banner after failed SendAndWait:\n%s", calls[2].Prompt)
		}
		if !strings.Contains(calls[3].Prompt, "[ROOM SWITCH: 이전 방(task:3) → 현재 방(grp:hackathon · Group Chat)") {
			t.Fatalf("call 3 retry lost switch banner:\n%s", calls[3].Prompt)
		}
		if strings.Contains(calls[4].Prompt, "[ROOM SWITCH:") || !strings.Contains(calls[4].Prompt, "[Room: task:9] (Task Topic Room)") {
			t.Fatalf("second bot first turn leaked room from Grok Bot:\n%s", calls[4].Prompt)
		}
	})

	t.Run("task to grp switch injects guard while preserving PeerOriginRoutes and grp anti-leak", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.setPeers([]hub.Peer{
			{ID: "human-ceo", Alias: "CEO", Role: "human", Kind: "human"},
			{ID: "peer-mac", Alias: "맥대표", Kind: "openbot"},
			{ID: "peer-hunter", Alias: "헌터", Kind: "openbot"},
		})
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)
		now := time.Date(2026, 12, 11, 16, 0, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		// 1. task:3 delegates to 맥대표 -> binds peer-mac -> task:3.
		h.processMessage(context.Background(), hub.Message{
			ID: 2201, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:3", Text: "맥대표에게 진행상황 물어봐",
		})
		// 2. Switch to grp:hackathon -> injects room switch banner.
		now = now.Add(time.Minute)
		h.processMessage(context.Background(), hub.Message{
			ID: 2202, FromID: "human-ceo", FromKind: "human", ToID: testGrokChildID,
			RoomID: "grp:hackathon", Text: "해커톤 일정 잡자",
		})
		// 3. peer-mac DM -> MUST still route back to task:3 via PeerOriginRoutes.
		h.processMessage(context.Background(), hub.Message{
			ID: 2203, FromID: "peer-mac", FromKind: "openbot", ToID: testGrokChildID,
			RoomID: "peer:peer-mac", Text: "맥대표 진행 보고 unique-guard-mac",
		})
		// 4. Unrelated peer-hunter DM -> MUST NOT leak into grp:hackathon; routes to direct:<childID>.
		h.processMessage(context.Background(), hub.Message{
			ID: 2204, FromID: "peer-hunter", FromKind: "openbot", ToID: testGrokChildID,
			RoomID: "peer:peer-hunter", Text: "헌터 독립 보고 unique-guard-hunter",
		})

		driver.mu.Lock()
		calls := append([]fakeGrokSendCall(nil), driver.sendCalls...)
		driver.mu.Unlock()
		if len(calls) != 4 {
			t.Fatalf("expected 4 calls, got %d", len(calls))
		}
		if !strings.Contains(calls[1].Prompt, "[ROOM SWITCH: 이전 방(task:3) → 현재 방(grp:hackathon · Group Chat)") {
			t.Fatalf("task:3 -> grp:hackathon switch banner missing:\n%s", calls[1].Prompt)
		}
		if !strings.Contains(calls[2].Prompt, "[ROOM SWITCH: 이전 방(grp:hackathon) → 현재 방(peer:peer-mac · Bot-to-Bot DM)") {
			t.Fatalf("grp:hackathon -> peer:peer-mac switch banner missing:\n%s", calls[2].Prompt)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 4 {
			t.Fatalf("expected 4 sends, got %d: %v", len(sends), sends)
		}
		if sends[2]["room_id"] != "task:3" || sends[2]["to_id"] != "human-ceo" {
			t.Fatalf("PeerOriginRoutes broken after room switch: %v", sends[2])
		}
		if sends[3]["room_id"] != "direct:"+testGrokChildID || sends[3]["to_id"] != "human-ceo" {
			t.Fatalf("grp:* anti-leak guard broken: %v", sends[3])
		}
	})
}

func TestGrokBotActiveTurnPreventsFollowupDoubleSendUnderRace(t *testing.T) {
	t.Run("concurrent PollFollowups while SendAndWait is active sends exactly once with reply_to_id", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.setPeers(legacyMachinePeers())
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})

		block := make(chan struct{})
		started := make(chan struct{}, 1)
		driver := &fakeGrokDriver{
			bots: []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}},
			snapshotRows: []GrokAssistantRow{
				{Key: "t100s0", Text: "seed", Idx: 0},
			},
			sendStarted: started,
			sendBlock:   block,
			sendResult: &GrokSendResult{
				Text:          "exact turn reply",
				BeforeKeys:    []string{"t100s0"},
				DeliveredKeys: []string{"t100s1"},
			},
		}

		h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h.Async = AsyncReceptionConfig{Enabled: true, AckDelay: 10 * time.Second}
		h.followupInterval = 5 * time.Millisecond
		h.followupStable = 8 * time.Millisecond

		mock.setMessages(false, hub.Message{
			ID: 52301, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:523", Text: "check double send race",
		})

		ctx, cancel := context.WithCancel(context.Background())
		var releaseOnce sync.Once
		release := func() { releaseOnce.Do(func() { close(block) }) }
		defer cancel()
		defer release()

		done := make(chan error, 1)
		go func() { done <- h.Run(ctx, 20*time.Millisecond, 50*time.Millisecond) }()

		select {
		case <-started:
		case <-time.After(2 * time.Second):
			t.Fatal("SendAndWait did not start")
		}

		// Simulate Grok finishing DOM render while SendAndWait is still inside its stability wait.
		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t100s0", Text: "seed", Idx: 0},
			{Key: "t100s1", Text: "exact turn reply", Idx: 1},
		}
		driver.mu.Unlock()

		// Let followTicker and direct concurrent PollFollowups tick well past followupStable (8ms).
		var pollWG sync.WaitGroup
		for i := 0; i < 4; i++ {
			pollWG.Add(1)
			go func() {
				defer pollWG.Done()
				for j := 0; j < 6; j++ {
					if sent := h.PollFollowups(ctx, 8*time.Millisecond); sent != 0 {
						t.Errorf("PollFollowups sent %d during active turn", sent)
					}
					time.Sleep(5 * time.Millisecond)
				}
			}()
		}
		pollWG.Wait()

		_, _, _, midSends, _, _, _ := mock.snapshot()
		if len(midSends) != 0 {
			t.Fatalf("PollFollowups emitted premature send while SendAndWait was active: %v", midSends)
		}

		// Release SendAndWait and wait for the single authoritative reply to land.
		release()
		deadline := time.Now().Add(2 * time.Second)
		for {
			_, _, _, sends, _, _, _ := mock.snapshot()
			if len(sends) >= 1 {
				break
			}
			if time.Now().After(deadline) {
				t.Fatal("turn reply was not delivered after SendAndWait completed")
			}
			time.Sleep(5 * time.Millisecond)
		}

		// Continue polling followups past stability window after turn completes -> still 0 duplicates.
		time.Sleep(35 * time.Millisecond)
		if sent := h.PollFollowups(ctx, 8*time.Millisecond); sent != 0 {
			t.Fatalf("post-turn PollFollowups emitted duplicate: sent=%d", sent)
		}

		cancel()
		select {
		case err := <-done:
			if err != nil {
				t.Fatalf("run error=%v", err)
			}
		case <-time.After(2 * time.Second):
			t.Fatal("run did not stop")
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 {
			t.Fatalf("expected exactly 1 send, got %d: %v", len(sends), sends)
		}
		if sends[0]["text"] != "exact turn reply" || sends[0]["room_id"] != "task:523" || sends[0]["reply_to_id"] != float64(52301) {
			t.Fatalf("unexpected send payload: %v", sends[0])
		}
	})

	t.Run("PollFollowups snapshot started just before SendAndWait aborts without double send", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)

		now := time.Date(2027, 1, 1, 12, 0, 0, 0, time.UTC)
		var nowMu sync.Mutex
		h.nowFn = func() time.Time {
			nowMu.Lock()
			defer nowMu.Unlock()
			return now
		}

		driver.snapshotRows = []GrokAssistantRow{{Key: "t101s0", Text: "seed", Idx: 0}}
		h.SeedActiveBot(context.Background())
		h.rememberHumanRoute("Grok Bot", "human-1", "task:523", testGrokChildID)

		// Pre-seed pending row just before a turn starts, then pause PollFollowups inside SnapshotActiveBot.
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t101s0", Text: "seed", Idx: 0},
			{Key: "t101s1", Text: "race boundary reply", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("initial pending pass sent=%d", sent)
		}
		nowMu.Lock()
		now = now.Add(25 * time.Millisecond)
		nowMu.Unlock()

		snapEntered := make(chan struct{})
		snapRelease := make(chan struct{})
		driver.mu.Lock()
		driver.snapshotFn = func(ctx context.Context) (string, []GrokAssistantRow, bool, string, error) {
			close(snapEntered)
			<-snapRelease
			return "Grok Bot", []GrokAssistantRow{
				{Key: "t101s0", Text: "seed", Idx: 0},
				{Key: "t101s1", Text: "race boundary reply", Idx: 1},
			}, false, "", nil
		}
		driver.sendResult = &GrokSendResult{
			Text:          "race boundary reply",
			BeforeKeys:    []string{"t101s0"},
			DeliveredKeys: []string{"t101s1"},
		}
		driver.mu.Unlock()

		pollDone := make(chan int, 1)
		go func() {
			pollDone <- h.PollFollowups(context.Background(), 10*time.Millisecond)
		}()

		<-snapEntered
		// Turn runs and completes while PollFollowups is mid-SnapshotActiveBot.
		h.processMessage(context.Background(), hub.Message{
			ID: 52302, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:523", Text: "trigger turn during snapshot",
		})
		close(snapRelease)

		if sent := <-pollDone; sent != 0 {
			t.Fatalf("stale PollFollowups sent=%d, want 0", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 || sends[0]["reply_to_id"] != float64(52302) || sends[0]["room_id"] != "task:523" {
			t.Fatalf("expected 1 authoritative send, got: %v", sends)
		}
	})
}

func TestGrokBotAllowsIdenticalReplyTextAcrossDistinctTurnsAndFollowups(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)

	now := time.Date(2027, 1, 1, 12, 10, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }

	driver.snapshotRows = []GrokAssistantRow{{Key: "t200s0", Text: "seed", Idx: 0}}
	h.SeedActiveBot(context.Background())

	// Turn 1 -> "OK" under key t200s1.
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "OK", BeforeKeys: []string{"t200s0"}, DeliveredKeys: []string{"t200s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 52311, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:7", Text: "first check",
	})

	// Turn 2 -> identical reply text "OK" under distinct key t201s1 MUST also be delivered!
	now = now.Add(2 * time.Second)
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{Text: "OK", BeforeKeys: []string{"t200s0", "t200s1"}, DeliveredKeys: []string{"t201s1"}}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 52312, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:7", Text: "second check",
	})

	// Delayed async follow-up with distinct key t201s2 and identical text "OK" MUST also be delivered!
	driver.mu.Lock()
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "t200s0", Text: "seed", Idx: 0},
		{Key: "t200s1", Text: "OK", Idx: 1},
		{Key: "t201s1", Text: "OK", Idx: 2},
		{Key: "t201s2", Text: "OK", Idx: 3},
	}
	driver.mu.Unlock()
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("first followup stability pass sent=%d, want 0", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("second followup pass sent=%d, want 1", sent)
	}
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("third followup pass resent=%d, want 0", sent)
	}

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 3 {
		t.Fatalf("expected 3 deliveries (2 distinct turns + 1 distinct followup), got %d: %v", len(sends), sends)
	}
	if sends[0]["text"] != "OK" || sends[0]["reply_to_id"] != float64(52311) || sends[0]["room_id"] != "task:7" {
		t.Fatalf("turn 1 payload wrong: %v", sends[0])
	}
	if sends[1]["text"] != "OK" || sends[1]["reply_to_id"] != float64(52312) || sends[1]["room_id"] != "task:7" {
		t.Fatalf("turn 2 payload wrong: %v", sends[1])
	}
	if sends[2]["text"] != "OK" || sends[2]["room_id"] != "task:7" {
		t.Fatalf("followup payload wrong: %v", sends[2])
	}
	if _, hasReplyTo := sends[2]["reply_to_id"]; hasReplyTo {
		t.Fatalf("genuine followup should not set reply_to_id: %v", sends[2])
	}
}

func TestGrokBotSendFailureReleasesClaimAndRetryRecovers(t *testing.T) {
	t.Run("followup send failure releases claim and succeeds on next poll", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)

		now := time.Date(2027, 1, 1, 12, 20, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		driver.snapshotRows = []GrokAssistantRow{{Key: "t300s0", Text: "seed", Idx: 0}}
		h.SeedActiveBot(context.Background())
		h.rememberHumanRoute("Grok Bot", "human-1", "task:30", testGrokChildID)

		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t300s0", Text: "seed", Idx: 0},
			{Key: "t300s1", Text: "retryable followup", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("initial stability poll sent=%d", sent)
		}
		now = now.Add(20 * time.Millisecond)

		// Fail first /send-message attempt with HTTP 500.
		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("failed send should report sent=0, got %d", sent)
		}

		// Claim must be released and key must NOT be marked delivered.
		h.mu.RLock()
		stillClaimed := h.isRowKeyClaimedLocked("Grok Bot", "t300s1")
		markedDelivered := h.isDeliveredKeyLocked("Grok Bot", "t300s1")
		h.mu.RUnlock()
		if stillClaimed || markedDelivered {
			t.Fatalf("after failure: stillClaimed=%v markedDelivered=%v (both must be false)", stillClaimed, markedDelivered)
		}

		// Next poll recovers cleanly.
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("retry poll sent=%d, want 1", sent)
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-recovery poll resent=%d, want 0", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 || sends[0]["text"] != "retryable followup" || sends[0]["room_id"] != "task:30" {
			t.Fatalf("recovered followup sends=%v", sends)
		}
	})

	t.Run("direct turn send failure releases claim so followup recovers without loss", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "recoverable turn answer",
				BeforeKeys:    []string{"t301s0"},
				DeliveredKeys: []string{"t301s1"},
			},
		}
		h := newGrokTestHost(t, mock, driver)

		now := time.Date(2027, 1, 1, 12, 25, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		// Fail the direct turn send once (500 is non-retried by hub.Client.do).
		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 52321, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "need answer",
		})

		h.mu.RLock()
		stillClaimed := h.isRowKeyClaimedLocked("Grok Bot", "t301s1")
		markedDelivered := h.isDeliveredKeyLocked("Grok Bot", "t301s1")
		isPending := h.isPendingRowKeyLocked("Grok Bot", "t301s1")
		h.mu.RUnlock()
		if stillClaimed || markedDelivered || !isPending {
			t.Fatalf("failed turn state wrong: claimed=%v delivered=%v pending=%v", stillClaimed, markedDelivered, isPending)
		}

		// Recovery via PollFollowups once hub is healthy again delivers persisted pending reply with exact reply_to_id.
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t301s0", Text: "seed", Idx: 0},
			{Key: "t301s1", Text: "recoverable turn answer", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("recovery poll sent=%d, want 1", sent)
		}
		now = now.Add(20 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-recovery poll resent=%d, want 0", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 || sends[0]["text"] != "recoverable turn answer" || sends[0]["room_id"] != "task:31" || sends[0]["reply_to_id"] != float64(52321) {
			t.Fatalf("recovered sends=%v", sends)
		}
	})

	t.Run("streamed partial bubble failure retries only failed bubble key", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{
			sendFn: func(ctx context.Context, botName, prompt string, opts GrokSendOptions) (*GrokSendResult, error) {
				opts.OnBubble("t302s1", "first bubble ok", nil)
				opts.OnBubble("t302s2", "second bubble fails once", nil)
				return &GrokSendResult{
					Text:          "first bubble ok\n\nsecond bubble fails once",
					BeforeKeys:    []string{"t302s0"},
					DeliveredKeys: []string{"t302s1", "t302s2"},
				}, nil
			},
		}
		h := newGrokTestHost(t, mock, driver)

		now := time.Date(2027, 1, 1, 12, 28, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		// Fail only the 2nd send attempt (bubble 2; HTTP 500 definite failure).
		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 2 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 52322, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:32", Text: "stream two bubbles",
		})

		h.mu.RLock()
		k1Delivered := h.isDeliveredKeyLocked("Grok Bot", "t302s1")
		k2Delivered := h.isDeliveredKeyLocked("Grok Bot", "t302s2")
		k2Claimed := h.isRowKeyClaimedLocked("Grok Bot", "t302s2")
		k2Pending := h.isPendingRowKeyLocked("Grok Bot", "t302s2")
		h.mu.RUnlock()
		if !k1Delivered || k2Delivered || k2Claimed || !k2Pending {
			t.Fatalf("partial bubble state wrong: k1Delivered=%v k2Delivered=%v k2Claimed=%v k2Pending=%v", k1Delivered, k2Delivered, k2Claimed, k2Pending)
		}

		// Followup poll retries ONLY t302s2; t302s1 is never resent.
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "t302s0", Text: "seed", Idx: 0},
			{Key: "t302s1", Text: "first bubble ok", Idx: 1},
			{Key: "t302s2", Text: "second bubble fails once", Idx: 2},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("followup retry of failed bubble sent=%d, want 1", sent)
		}
		now = now.Add(20 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-recovery followup poll resent=%d, want 0", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 2 {
			t.Fatalf("expected 2 total sends (bubble 1 + recovered bubble 2), got %d: %v", len(sends), sends)
		}
		if sends[0]["text"] != "first bubble ok" || sends[0]["reply_to_id"] != float64(52322) {
			t.Fatalf("bubble 1 payload wrong: %v", sends[0])
		}
		if sends[1]["text"] != "second bubble fails once" || sends[1]["room_id"] != "task:32" {
			t.Fatalf("recovered bubble 2 payload wrong: %v", sends[1])
		}
		if _, hasReplyTo := sends[1]["reply_to_id"]; hasReplyTo {
			t.Fatalf("second bubble retry should not set reply_to_id: %v", sends[1])
		}
	})
}

func TestGrokBotDelayedAsyncFollowupAfterTurnCompletion(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{
		sendResult: &GrokSendResult{
			Text:          "initial reply",
			BeforeKeys:    []string{"t400s0"},
			DeliveredKeys: []string{"t400s1"},
		},
	}
	h := newGrokTestHost(t, mock, driver)

	now := time.Date(2027, 1, 1, 12, 30, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }

	// 1. Direct turn finishes.
	h.processMessage(context.Background(), hub.Message{
		ID: 52331, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:42", Text: "run deep check",
	})

	// 2. Immediate PollFollowups sees only t400s1 -> 0 duplicates.
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "t400s0", Text: "seed", Idx: 0},
		{Key: "t400s1", Text: "initial reply", Idx: 1},
	}
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("post-turn poll sent=%d, want 0", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("post-turn stable poll resent turn reply: sent=%d", sent)
	}

	// 3. Genuine delayed async follow-up bubble t400s2 arrives later -> delivered cleanly!
	now = now.Add(30 * time.Second)
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "t400s0", Text: "seed", Idx: 0},
		{Key: "t400s1", Text: "initial reply", Idx: 1},
		{Key: "t400s2", Text: "delayed async result", Idx: 2},
	}
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("first delayed followup poll sent=%d before stability", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("delayed followup poll sent=%d, want 1", sent)
	}
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("delayed followup resent=%d, want 0", sent)
	}

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 2 {
		t.Fatalf("expected 2 sends (direct reply + delayed followup), got %d: %v", len(sends), sends)
	}
	if sends[0]["text"] != "initial reply" || sends[0]["reply_to_id"] != float64(52331) || sends[0]["room_id"] != "task:42" {
		t.Fatalf("direct reply wrong: %v", sends[0])
	}
	if sends[1]["text"] != "delayed async result" || sends[1]["room_id"] != "task:42" {
		t.Fatalf("delayed followup wrong: %v", sends[1])
	}
	if _, hasReplyTo := sends[1]["reply_to_id"]; hasReplyTo {
		t.Fatalf("delayed followup must not set reply_to_id: %v", sends[1])
	}
}

func TestGrokBotDeliveredKeysPersistAcrossRestartWithoutDuplicateResend(t *testing.T) {
	mock := newGrokHubMock(t)
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})

	now := time.Date(2027, 1, 1, 12, 40, 0, 0, time.UTC)
	driver := &fakeGrokDriver{
		sendResult: &GrokSendResult{
			Text:          "persisted turn reply",
			BeforeKeys:    []string{"t500s0"},
			DeliveredKeys: []string{"t500s1"},
		},
	}

	h1 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h1.nowFn = func() time.Time { return now }
	h1.mu.Lock()
	h1.state.PeerID = testGrokHostID
	h1.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
	h1.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h1.mu.Unlock()

	// Deliver turn reply t500s1 and async followup t500s2 before restart.
	h1.processMessage(context.Background(), hub.Message{
		ID: 52341, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:50", Text: "before restart",
	})
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "t500s0", Text: "seed", Idx: 0},
		{Key: "t500s1", Text: "persisted turn reply", Idx: 1},
		{Key: "t500s2", Text: "persisted followup", Idx: 2},
	}
	_ = h1.PollFollowups(context.Background(), 10*time.Millisecond)
	now = now.Add(20 * time.Millisecond)
	if sent := h1.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("pre-restart followup sent=%d, want 1", sent)
	}

	// Simulate full process restart with a brand-new DynamicGrokBotHost reading bridge-state.json.
	h2 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h2.nowFn = func() time.Time { return now }
	h2.mu.Lock()
	h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h2.seededBots["Grok Bot"] = true
	h2.mu.Unlock()

	h2.mu.RLock()
	hasK1 := h2.isDeliveredKeyLocked("Grok Bot", "t500s1")
	hasK2 := h2.isDeliveredKeyLocked("Grok Bot", "t500s2")
	h2.mu.RUnlock()
	if !hasK1 || !hasK2 {
		t.Fatalf("restarted host lost persisted delivered keys: hasK1=%v hasK2=%v", hasK1, hasK2)
	}

	// Even with seededBots already true and old rows still visible, restarted host sends 0 duplicates.
	if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("restarted host resent old rows (pass 1): sent=%d", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("restarted host resent old rows (pass 2): sent=%d", sent)
	}

	// Brand-new row t500s3 arriving after restart IS delivered cleanly.
	driver.snapshotRows = append(driver.snapshotRows, GrokAssistantRow{Key: "t500s3", Text: "post-restart followup", Idx: 3})
	if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("post-restart new row sent before stability: %d", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("post-restart new row sent=%d, want 1", sent)
	}

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 3 {
		t.Fatalf("expected 3 total sends across restart, got %d: %v", len(sends), sends)
	}
	if sends[2]["text"] != "post-restart followup" || sends[2]["room_id"] != "task:50" {
		t.Fatalf("post-restart followup payload wrong: %v", sends[2])
	}
}

func TestGrokBotPendingDeliverySurvivesDifferentRoomTurnAndBeforeKeys(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)

	now := time.Date(2027, 1, 1, 13, 0, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }

	// Fail Request 801's /send-message attempt with HTTP 500; succeed all later sends.
	mock.mu.Lock()
	mock.sendFailFn = func(attempt int, body map[string]any) int {
		if attempt == 1 {
			return http.StatusInternalServerError
		}
		return 0
	}
	mock.mu.Unlock()

	// 1. Request 801 in task:31 produces row r1 -> send fails HTTP 500.
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{
		Text:          "answer for 801",
		BeforeKeys:    []string{"r0"},
		DeliveredKeys: []string{"r1"},
	}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 801, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:31", Text: "first question in task 31",
	})

	h.mu.RLock()
	r1PendingBeforeB := h.isPendingRowKeyLocked("Grok Bot", "r1")
	r1DeliveredBeforeB := h.isDeliveredKeyLocked("Grok Bot", "r1")
	h.mu.RUnlock()
	if !r1PendingBeforeB || r1DeliveredBeforeB {
		t.Fatalf("after 801 failure: pending=%v delivered=%v (want true, false)", r1PendingBeforeB, r1DeliveredBeforeB)
	}

	// 2. Request 802 in DIFFERENT room task:32 (and different human) succeeds; BeforeKeys includes r1!
	now = now.Add(5 * time.Second)
	driver.mu.Lock()
	driver.sendResult = &GrokSendResult{
		Text:          "answer for 802",
		BeforeKeys:    []string{"r0", "r1"},
		DeliveredKeys: []string{"r2"},
	}
	driver.mu.Unlock()
	h.processMessage(context.Background(), hub.Message{
		ID: 802, FromID: "human-2", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:32", Text: "second question in task 32",
	})

	// BeforeKeys from Request 802 MUST NOT overwrite pending r1 as delivered.
	h.mu.RLock()
	r1PendingAfterB := h.isPendingRowKeyLocked("Grok Bot", "r1")
	r1DeliveredAfterB := h.isDeliveredKeyLocked("Grok Bot", "r1")
	r2DeliveredAfterB := h.isDeliveredKeyLocked("Grok Bot", "r2")
	h.mu.RUnlock()
	if !r1PendingAfterB || r1DeliveredAfterB || !r2DeliveredAfterB {
		t.Fatalf("after 802 success: r1Pending=%v r1Delivered=%v r2Delivered=%v (want true, false, true)", r1PendingAfterB, r1DeliveredAfterB, r2DeliveredAfterB)
	}

	// 3. PollFollowups retries r1 using its EXACT immutable original route (task:31, human-1, reply_to_id=801).
	driver.mu.Lock()
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "r0", Text: "seed", Idx: 0},
		{Key: "r1", Text: "answer for 801", Idx: 1},
		{Key: "r2", Text: "answer for 802", Idx: 2},
	}
	driver.mu.Unlock()
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("PollFollowups retry sent=%d, want 1", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("post-retry PollFollowups resent=%d, want 0", sent)
	}

	h.mu.RLock()
	r1PendingFinal := h.isPendingRowKeyLocked("Grok Bot", "r1")
	r1DeliveredFinal := h.isDeliveredKeyLocked("Grok Bot", "r1")
	h.mu.RUnlock()
	if r1PendingFinal || !r1DeliveredFinal {
		t.Fatalf("after retry: r1Pending=%v r1Delivered=%v (want false, true)", r1PendingFinal, r1DeliveredFinal)
	}

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 2 {
		t.Fatalf("expected 2 sends (802 + retried 801), got %d: %v", len(sends), sends)
	}
	if sends[0]["room_id"] != "task:32" || sends[0]["to_id"] != "human-2" || sends[0]["reply_to_id"] != float64(802) || sends[0]["text"] != "answer for 802" {
		t.Fatalf("request 802 send wrong: %v", sends[0])
	}
	if sends[1]["from_id"] != testGrokChildID || sends[1]["to_id"] != "human-1" || sends[1]["room_id"] != "task:31" || sends[1]["reply_to_id"] != float64(801) || sends[1]["text"] != "answer for 801" {
		t.Fatalf("retried request 801 lost original route/reply_to_id: %v", sends[1])
	}
}

func TestGrokBotPendingDeliverySurvivesRestartAndSeedActiveBot(t *testing.T) {
	t.Run("restart plus SeedActiveBot does not wipe pending r1 and recovers exact route", func(t *testing.T) {
		mock := newGrokHubMock(t)
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		now := time.Date(2027, 1, 1, 13, 10, 0, 0, time.UTC)

		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "persisted answer 801",
				Media:         []GrokMedia{{Kind: "image", Src: "data:image/png;base64,AAA"}},
				BeforeKeys:    []string{"r0"},
				DeliveredKeys: []string{"r1"},
			},
			fetchFn: func(ctx context.Context, src, fallbackKind string) ([]byte, string, string, error) {
				return []byte("png-bytes"), "chart.png", "image/png", nil
			},
		}

		h1 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h1.nowFn = func() time.Time { return now }
		h1.mu.Lock()
		h1.state.PeerID = testGrokHostID
		h1.state.HubSendIdempotency = true
		h1.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
		h1.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h1.mu.Unlock()

		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h1.processMessage(context.Background(), hub.Message{
			ID: 801, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "question before crash",
		})

		// Verify persisted bridge-state.json contains pending r1.
		diskState := loadGrokBridgeState(filepath.Join(dir, "bridge-state.json"), "GrokBot")
		rec, ok := diskState.PendingDeliveries["Grok Bot"]["r1"]
		if !ok || rec.RoomID != "task:31" || rec.ReplyToID != 801 || rec.ToID != "human-1" || rec.FromID != testGrokChildID || len(rec.AttachmentIDs) != 1 {
			t.Fatalf("persisted pending record wrong: ok=%v rec=%+v", ok, rec)
		}

		// Simulate full process restart.
		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "r0", Text: "seed", Idx: 0},
			{Key: "r1", Text: "persisted answer 801", Idx: 1},
		}
		driver.mu.Unlock()

		h2 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h2.nowFn = func() time.Time { return now }
		h2.mu.Lock()
		h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h2.mu.Unlock()

		// SeedActiveBot sees r1 in DOM -> MUST NOT overwrite pending r1 as delivered.
		h2.SeedActiveBot(context.Background())
		h2.mu.RLock()
		r0Del := h2.isDeliveredKeyLocked("Grok Bot", "r0")
		r1Del := h2.isDeliveredKeyLocked("Grok Bot", "r1")
		r1Pend := h2.isPendingRowKeyLocked("Grok Bot", "r1")
		h2.mu.RUnlock()
		if !r0Del || r1Del || !r1Pend {
			t.Fatalf("SeedActiveBot corrupted pending r1: r0Del=%v r1Del=%v r1Pend=%v", r0Del, r1Del, r1Pend)
		}

		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("post-restart PollFollowups sent=%d, want 1", sent)
		}
		now = now.Add(20 * time.Millisecond)
		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-restart second PollFollowups resent=%d, want 0", sent)
		}

		_, _, _, sends, _, _, uploads := mock.snapshot()
		if len(sends) != 1 {
			t.Fatalf("expected 1 recovered send, got %d: %v", len(sends), sends)
		}
		if len(uploads) != 1 {
			t.Fatalf("expected attachment to be reused without re-upload, uploads=%d", len(uploads))
		}
		atts, _ := sends[0]["attachments"].([]any)
		if sends[0]["from_id"] != testGrokChildID || sends[0]["to_id"] != "human-1" || sends[0]["room_id"] != "task:31" || sends[0]["reply_to_id"] != float64(801) || sends[0]["text"] != "persisted answer 801" || len(atts) != 1 {
			t.Fatalf("recovered send payload wrong: %v", sends[0])
		}
	})

	t.Run("restart then Request B in different room with BeforeKeys then PollFollowups recovers r1", func(t *testing.T) {
		mock := newGrokHubMock(t)
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		now := time.Date(2027, 1, 1, 13, 15, 0, 0, time.UTC)

		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "answer 801 before restart",
				BeforeKeys:    []string{"r0"},
				DeliveredKeys: []string{"r1"},
			},
		}

		h1 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h1.nowFn = func() time.Time { return now }
		h1.mu.Lock()
		h1.state.PeerID = testGrokHostID
		h1.state.HubSendIdempotency = true
		h1.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
		h1.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h1.mu.Unlock()

		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h1.processMessage(context.Background(), hub.Message{
			ID: 801, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "req 801",
		})

		// Restart host, run SeedActiveBot, then handle Request 802 in task:32 with BeforeKeys containing r1.
		h2 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h2.nowFn = func() time.Time { return now }
		h2.mu.Lock()
		h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h2.mu.Unlock()

		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "r0", Text: "seed", Idx: 0},
			{Key: "r1", Text: "answer 801 before restart", Idx: 1},
		}
		driver.mu.Unlock()
		h2.SeedActiveBot(context.Background())

		driver.mu.Lock()
		driver.sendResult = &GrokSendResult{
			Text:          "answer 802 after restart",
			BeforeKeys:    []string{"r0", "r1"},
			DeliveredKeys: []string{"r2"},
		}
		driver.mu.Unlock()
		h2.processMessage(context.Background(), hub.Message{
			ID: 802, FromID: "human-2", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:32", Text: "req 802",
		})

		driver.mu.Lock()
		driver.snapshotRows = append(driver.snapshotRows, GrokAssistantRow{Key: "r2", Text: "answer 802 after restart", Idx: 2})
		driver.mu.Unlock()
		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("PollFollowups after restart+B sent=%d, want 1", sent)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 2 {
			t.Fatalf("expected 2 sends, got %d: %v", len(sends), sends)
		}
		if sends[0]["room_id"] != "task:32" || sends[0]["reply_to_id"] != float64(802) {
			t.Fatalf("request 802 send wrong: %v", sends[0])
		}
		if sends[1]["room_id"] != "task:31" || sends[1]["to_id"] != "human-1" || sends[1]["reply_to_id"] != float64(801) || sends[1]["text"] != "answer 801 before restart" {
			t.Fatalf("recovered r1 after restart+B wrong: %v", sends[1])
		}
	})
}

func TestGrokBotFailedFirstStreamedBubblePreservesReplyToID(t *testing.T) {
	t.Run("single failed first streamed bubble preserves reply_to_id=m.ID on retry", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{
			sendFn: func(ctx context.Context, botName, prompt string, opts GrokSendOptions) (*GrokSendResult, error) {
				opts.OnBubble("sb1", "first streamed bubble", nil)
				return &GrokSendResult{
					Text:          "first streamed bubble",
					BeforeKeys:    []string{"sb0"},
					DeliveredKeys: []string{"sb1"},
				}, nil
			},
		}
		h := newGrokTestHost(t, mock, driver)

		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 901, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:41", Text: "stream one bubble",
		})

		// sendTurnReply must NOT immediately double-attempt sb1 during the same turn.
		mock.mu.Lock()
		attemptsAfterTurn := mock.sendAttempts
		mock.mu.Unlock()
		if attemptsAfterTurn != 1 {
			t.Fatalf("expected exactly 1 send attempt during turn, got %d", attemptsAfterTurn)
		}

		// Subsequent turn in another room with BeforeKeys=[sb0, sb1] must not erase sb1.
		driver.mu.Lock()
		driver.sendFn = nil
		driver.sendResult = &GrokSendResult{
			Text:          "other room reply",
			BeforeKeys:    []string{"sb0", "sb1"},
			DeliveredKeys: []string{"sb2"},
		}
		driver.mu.Unlock()
		h.processMessage(context.Background(), hub.Message{
			ID: 902, FromID: "human-2", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:42", Text: "other room turn",
		})

		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "sb0", Text: "seed", Idx: 0},
			{Key: "sb1", Text: "first streamed bubble", Idx: 1},
			{Key: "sb2", Text: "other room reply", Idx: 2},
		}
		driver.mu.Unlock()
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("PollFollowups retry sent=%d, want 1", sent)
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-retry PollFollowups resent=%d, want 0", sent)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 2 {
			t.Fatalf("expected 2 sends, got %d: %v", len(sends), sends)
		}
		if sends[1]["text"] != "first streamed bubble" || sends[1]["room_id"] != "task:41" || sends[1]["to_id"] != "human-1" || sends[1]["reply_to_id"] != float64(901) {
			t.Fatalf("retried first streamed bubble lost reply_to_id or route: %v", sends[1])
		}
	})

	t.Run("failed first streamed bubble plus succeeded second bubble preserves reply_to_id on first bubble retry", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{
			sendFn: func(ctx context.Context, botName, prompt string, opts GrokSendOptions) (*GrokSendResult, error) {
				opts.OnBubble("sb2_1", "bubble one fails once", nil)
				opts.OnBubble("sb2_2", "bubble two succeeds", nil)
				return &GrokSendResult{
					Text:          "bubble one fails once\n\nbubble two succeeds",
					BeforeKeys:    []string{"sb2_0"},
					DeliveredKeys: []string{"sb2_1", "sb2_2"},
				}, nil
			},
		}
		h := newGrokTestHost(t, mock, driver)

		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 903, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:43", Text: "two bubbles first fails",
		})

		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "sb2_0", Text: "seed", Idx: 0},
			{Key: "sb2_1", Text: "bubble one fails once", Idx: 1},
			{Key: "sb2_2", Text: "bubble two succeeds", Idx: 2},
		}
		driver.mu.Unlock()
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("PollFollowups retry of first bubble sent=%d, want 1", sent)
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-retry PollFollowups resent=%d, want 0", sent)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 2 {
			t.Fatalf("expected 2 sends (bubble 2 + retried bubble 1), got %d: %v", len(sends), sends)
		}
		if sends[0]["text"] != "bubble two succeeds" || sends[0]["room_id"] != "task:43" {
			t.Fatalf("bubble 2 send wrong: %v", sends[0])
		}
		if _, hasReplyTo := sends[0]["reply_to_id"]; hasReplyTo {
			t.Fatalf("bubble 2 should not steal reply_to_id owned by pending bubble 1: %v", sends[0])
		}
		if sends[1]["text"] != "bubble one fails once" || sends[1]["room_id"] != "task:43" || sends[1]["reply_to_id"] != float64(903) {
			t.Fatalf("retried bubble 1 did not preserve reply_to_id=903: %v", sends[1])
		}
	})
}

func TestGrokBotAmbiguousSendTimeoutDoesNotDuplicateSend(t *testing.T) {
	t.Run("post-commit HTTP timeout suppresses blind retry across PollFollowups, next turn, and restart", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.legacyNoIdempotency = true
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		hc.HTTP = &http.Client{Timeout: 45 * time.Millisecond}

		now := time.Date(2027, 1, 1, 13, 30, 0, 0, time.UTC)
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "committed before timeout",
				BeforeKeys:    []string{"amb0"},
				DeliveredKeys: []string{"amb1"},
			},
		}

		h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h.nowFn = func() time.Time { return now }
		h.mu.Lock()
		h.state.PeerID = testGrokHostID
		h.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
		h.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h.mu.Unlock()

		handlerDone := make(chan struct{}, 1)
		mock.mu.Lock()
		mock.sendAfterCommitFn = func(attempt int, body map[string]any) {
			if attempt == 1 {
				time.Sleep(150 * time.Millisecond)
				select {
				case handlerDone <- struct{}{}:
				default:
				}
			}
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 951, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:55", Text: "trigger ambiguous timeout",
		})

		select {
		case <-handlerDone:
		case <-time.After(2 * time.Second):
			t.Fatal("mock server handler did not finish")
		}

		// Must be classified as unknown (NOT pending, NOT claimed) and must NOT have retried inside HTTP client.
		h.mu.RLock()
		isUnknown := h.isUnknownRowKeyLocked("Grok Bot", "amb1")
		isPending := h.isPendingRowKeyLocked("Grok Bot", "amb1")
		isClaimed := h.isRowKeyClaimedLocked("Grok Bot", "amb1")
		h.mu.RUnlock()
		if !isUnknown || isPending || isClaimed {
			t.Fatalf("ambiguous timeout state wrong: unknown=%v pending=%v claimed=%v", isUnknown, isPending, isClaimed)
		}

		mock.mu.Lock()
		attemptsAfterTimeout := mock.sendAttempts
		mock.sendAfterCommitFn = nil
		mock.mu.Unlock()
		if attemptsAfterTimeout != 1 {
			t.Fatalf("ambiguous timeout triggered blind HTTP retries: attempts=%d, want 1", attemptsAfterTimeout)
		}

		// Restore healthy client timeout and verify PollFollowups, next turn, and restart NEVER blind-resend amb1.
		hc.HTTP = &http.Client{Timeout: 5 * time.Second}
		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "amb0", Text: "seed", Idx: 0},
			{Key: "amb1", Text: "committed before timeout", Idx: 1},
		}
		driver.mu.Unlock()
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("PollFollowups resent ambiguous row (pass 1): sent=%d", sent)
		}
		now = now.Add(30 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("PollFollowups resent ambiguous row (pass 2): sent=%d", sent)
		}

		// Next turn succeeds normally without resending amb1.
		driver.mu.Lock()
		driver.sendResult = &GrokSendResult{
			Text:          "subsequent normal reply",
			BeforeKeys:    []string{"amb0", "amb1"},
			DeliveredKeys: []string{"amb2"},
		}
		driver.mu.Unlock()
		h.processMessage(context.Background(), hub.Message{
			ID: 952, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:56", Text: "next question",
		})

		// Restart from bridge-state.json -> amb1 stays unknown and is never blind-resent.
		driver.mu.Lock()
		driver.snapshotRows = append(driver.snapshotRows, GrokAssistantRow{Key: "amb2", Text: "subsequent normal reply", Idx: 2})
		driver.mu.Unlock()
		h2 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h2.nowFn = func() time.Time { return now }
		h2.mu.Lock()
		h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h2.mu.Unlock()
		h2.SeedActiveBot(context.Background())
		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("restarted host resent ambiguous row: sent=%d", sent)
		}
		now = now.Add(30 * time.Millisecond)
		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("restarted host resent ambiguous row (pass 2): sent=%d", sent)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 2 {
			t.Fatalf("expected exactly 2 committed hub messages (1 amb1 + 1 amb2), got %d: %v", len(sends), sends)
		}
		if sends[0]["text"] != "committed before timeout" || sends[0]["reply_to_id"] != float64(951) {
			t.Fatalf("first committed message wrong: %v", sends[0])
		}
		if sends[1]["text"] != "subsequent normal reply" || sends[1]["reply_to_id"] != float64(952) {
			t.Fatalf("second committed message wrong: %v", sends[1])
		}
	})

	t.Run("HTTP 504 gateway timeout is treated as ambiguous and not blind-resent", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.legacyNoIdempotency = true
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "maybe committed behind proxy",
				BeforeKeys:    []string{"g504_0"},
				DeliveredKeys: []string{"g504_1"},
			},
		}
		h := newGrokTestHost(t, mock, driver)
		now := time.Date(2027, 1, 1, 13, 35, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		mock.mu.Lock()
		mock.sendFailFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusGatewayTimeout
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 954, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:58", Text: "proxy timeout",
		})

		h.mu.RLock()
		isUnknown := h.isUnknownRowKeyLocked("Grok Bot", "g504_1")
		isPending := h.isPendingRowKeyLocked("Grok Bot", "g504_1")
		h.mu.RUnlock()
		if !isUnknown || isPending {
			t.Fatalf("504 classification wrong: unknown=%v pending=%v", isUnknown, isPending)
		}

		driver.snapshotRows = []GrokAssistantRow{
			{Key: "g504_0", Text: "seed", Idx: 0},
			{Key: "g504_1", Text: "maybe committed behind proxy", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("504 row should not be blind-resent (pass 1): sent=%d", sent)
		}
		now = now.Add(30 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("504 row should not be blind-resent (pass 2): sent=%d", sent)
		}
	})

	t.Run("pre-send dial error is definite failure and recovers on retry", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "answer after connection refused",
				BeforeKeys:    []string{"dial0"},
				DeliveredKeys: []string{"dial1"},
			},
		}
		h := newGrokTestHost(t, mock, driver)

		// Closed local server guarantees a pre-send dial error (connection refused).
		deadSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {}))
		deadURL := deadSrv.URL
		deadSrv.Close()

		liveURL := h.Hub.BaseURL
		h.Hub.BaseURL = deadURL

		h.processMessage(context.Background(), hub.Message{
			ID: 953, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:57", Text: "hub down during send",
		})

		h.mu.RLock()
		isPending := h.isPendingRowKeyLocked("Grok Bot", "dial1")
		isUnknown := h.isUnknownRowKeyLocked("Grok Bot", "dial1")
		h.mu.RUnlock()
		if !isPending || isUnknown {
			t.Fatalf("pre-send dial error classification wrong: pending=%v unknown=%v", isPending, isUnknown)
		}

		// Hub comes back online -> PollFollowups recovers dial1 with exact route & reply_to_id.
		h.Hub.BaseURL = liveURL
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "dial0", Text: "seed", Idx: 0},
			{Key: "dial1", Text: "answer after connection refused", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("PollFollowups recovery after dial error sent=%d, want 1", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 || sends[0]["room_id"] != "task:57" || sends[0]["reply_to_id"] != float64(953) || sends[0]["text"] != "answer after connection refused" {
			t.Fatalf("recovered send after dial error wrong: %v", sends)
		}
	})
}

func TestGrokBotCrashAfterCommitBeforeSaveDeduplicatesOnRestart(t *testing.T) {
	t.Run("commit-after-before-save replays exact idempotency_key and commits exactly once", func(t *testing.T) {
		mock := newGrokHubMock(t)
		dir := t.TempDir()
		stateFile := filepath.Join(dir, "bridge-state.json")
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		now := time.Date(2027, 1, 1, 14, 0, 0, 0, time.UTC)

		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "answer committed before crash",
				BeforeKeys:    []string{"c1_0"},
				DeliveredKeys: []string{"c1_1"},
			},
		}

		h1 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h1.nowFn = func() time.Time { return now }
		h1.mu.Lock()
		h1.state.PeerID = testGrokHostID
		h1.state.HubSendIdempotency = true
		h1.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
		h1.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h1.mu.Unlock()

		// Capture the exact pre-send bridge-state.json bytes (written BEFORE HTTP POST /send-message)
		// and simulate a hard crash before the post-send saveState() can persist DeliveredKeys.
		var preSaveBytes []byte
		var preSendCaptured bool
		h1.saveStateFn = func(path string, st GrokBridgeState) error {
			if !preSendCaptured {
				if rec, ok := st.PendingDeliveries["Grok Bot"]["c1_1"]; ok && rec.IdempotencyKey != "" {
					if err := saveGrokBridgeState(path, st); err != nil {
						return err
					}
					b, err := os.ReadFile(path)
					if err != nil {
						return err
					}
					preSaveBytes = b
					preSendCaptured = true
					return nil
				}
				return saveGrokBridgeState(path, st)
			}
			// Simulate process crash before post-send saveState reaches disk.
			return nil
		}

		h1.processMessage(context.Background(), hub.Message{
			ID: 801, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "question before crash-after-commit",
		})

		if !preSendCaptured || len(preSaveBytes) == 0 {
			t.Fatal("expected pre-send outbox saveState to persist PendingDeliveries before HTTP send")
		}

		// Hub already committed attempt #1 with HTTP 200.
		_, _, _, sendsBeforeRestart, _, _, _ := mock.snapshot()
		if len(sendsBeforeRestart) != 1 {
			t.Fatalf("expected 1 committed message before restart, got %d", len(sendsBeforeRestart))
		}
		origKey, _ := sendsBeforeRestart[0]["idempotency_key"].(string)
		if origKey == "" {
			t.Fatalf("initial /send-message missing idempotency_key: %v", sendsBeforeRestart[0])
		}

		// Restore the pre-save bridge-state.json bytes into a fresh StateDir and boot a brand-new host.
		restartDir := t.TempDir()
		if err := os.WriteFile(filepath.Join(restartDir, "bridge-state.json"), preSaveBytes, 0600); err != nil {
			t.Fatalf("write pre-save state: %v", err)
		}
		if _, err := os.Stat(stateFile); err != nil {
			t.Fatalf("expected original pre-send state file on disk: %v", err)
		}
		hc2 := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: restartDir})
		driver.mu.Lock()
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "c1_0", Text: "seed", Idx: 0},
			{Key: "c1_1", Text: "answer committed before crash", Idx: 1},
		}
		driver.mu.Unlock()

		h2 := NewDynamicGrokBotHost(hc2, driver, "GrokBot")
		h2.nowFn = func() time.Time { return now }
		h2.mu.Lock()
		h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h2.mu.Unlock()

		// SeedActiveBot sees c1_1 in DOM -> must keep it pending, NOT overwrite as delivered.
		h2.SeedActiveBot(context.Background())
		pendingSnap := h2.PendingDeliveriesSnapshot()
		if pendingSnap["Grok Bot"]["c1_1"].IdempotencyKey != origKey {
			t.Fatalf("restarted pending entry did not preserve idempotency_key: got %q want %q",
				pendingSnap["Grok Bot"]["c1_1"].IdempotencyKey, origKey)
		}

		// PollFollowups replays the exact idempotency_key -> hub returns duplicate:true with 0 duplicate rows.
		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("restarted PollFollowups replay sent=%d, want 1", sent)
		}
		now = now.Add(20 * time.Millisecond)
		if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("subsequent PollFollowups sent=%d, want 0", sent)
		}

		_, _, _, sendsFinal, _, _, _ := mock.snapshot()
		mock.mu.Lock()
		dupReplays := mock.duplicateReplays
		totalAttempts := mock.sendAttempts
		mock.mu.Unlock()

		if len(sendsFinal) != 1 {
			t.Fatalf("expected EXACTLY 1 unique committed hub message after crash-after-commit restart, got %d: %v", len(sendsFinal), sendsFinal)
		}
		if dupReplays != 1 || totalAttempts != 2 {
			t.Fatalf("expected 2 HTTP attempts with 1 idempotent duplicate replay, got attempts=%d duplicateReplays=%d", totalAttempts, dupReplays)
		}
		if sendsFinal[0]["room_id"] != "task:31" || sendsFinal[0]["reply_to_id"] != float64(801) || sendsFinal[0]["to_id"] != "human-1" || sendsFinal[0]["text"] != "answer committed before crash" {
			t.Fatalf("committed payload mismatch: %v", sendsFinal[0])
		}
		if len(h2.PendingDeliveriesSnapshot()) != 0 || h2.UnknownDeliveryCount() != 0 {
			t.Fatalf("expected empty pending/unknown after replay, pending=%v unknown=%d", h2.PendingDeliveriesSnapshot(), h2.UnknownDeliveryCount())
		}
	})

	t.Run("409 idempotency_key_conflict surfaces operator-visible UnknownDelivery and stops auto-retry", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{}
		h := newGrokTestHost(t, mock, driver)

		var logs []string
		var logMu sync.Mutex
		h.Logger = func(msg string) {
			logMu.Lock()
			logs = append(logs, msg)
			logMu.Unlock()
		}

		// Pre-seed hub with an existing committed idempotency key for a DIFFERENT payload.
		conflictKey := "grok:conflict-key-fixed"
		mock.mu.Lock()
		mock.idemRecords[testGrokChildID+"\x00"+conflictKey] = grokIdemRecord{
			MessageID:   999,
			Fingerprint: "different-fingerprint",
			ToID:        "human-1",
			RoomID:      "task:99",
		}
		mock.mu.Unlock()

		// Place a pending delivery that reuses conflictKey with a mismatched payload.
		h.mu.Lock()
		h.state.PendingDeliveries = map[string]map[string]GrokPendingDelivery{
			"Grok Bot": {
				"conf1": {
					BotName:        "Grok Bot",
					RowKey:         "conf1",
					RowKeys:        []string{"conf1"},
					IdempotencyKey: conflictKey,
					FromID:         testGrokChildID,
					ToID:           "human-1",
					RoomID:         "task:31",
					ReplyToID:      801,
					Text:           "mutated payload",
					CreatedAt:      "2027-01-01T14:00:00Z",
				},
			},
		}
		h.mu.Unlock()

		if sent := h.RetryPendingDeliveries(context.Background()); sent != 0 {
			t.Fatalf("409 conflict should return sent=0, got %d", sent)
		}
		if len(h.PendingDeliveriesSnapshot()) != 0 {
			t.Fatalf("409 conflict must remove entry from auto-retry PendingDeliveries: %v", h.PendingDeliveriesSnapshot())
		}
		if h.UnknownDeliveryCount() != 1 {
			t.Fatalf("expected UnknownDeliveryCount=1, got %d", h.UnknownDeliveryCount())
		}
		unk := h.UnknownDeliveriesSnapshot()["Grok Bot"]["conf1"]
		if unk.Reason != "idempotency_key_conflict" || unk.IdempotencyKey != conflictKey {
			t.Fatalf("unexpected unknown conflict record: %+v", unk)
		}
		// Subsequent retry sends 0 additional HTTP requests.
		mock.mu.Lock()
		attemptsAfterConflict := mock.sendAttempts
		conflicts := mock.conflictRejects
		mock.mu.Unlock()
		if conflicts != 1 || attemptsAfterConflict != 1 {
			t.Fatalf("expected 1 conflict attempt, got attempts=%d conflicts=%d", attemptsAfterConflict, conflicts)
		}
		if sent := h.RetryPendingDeliveries(context.Background()); sent != 0 {
			t.Fatalf("second RetryPendingDeliveries should do nothing, got %d", sent)
		}
		mock.mu.Lock()
		attemptsAfterSecond := mock.sendAttempts
		mock.mu.Unlock()
		if attemptsAfterSecond != 1 {
			t.Fatalf("409 conflict must not endlessly retry: attempts=%d", attemptsAfterSecond)
		}

		logMu.Lock()
		joined := strings.Join(logs, "\n")
		logMu.Unlock()
		if !strings.Contains(joined, "WARNING: unknown delivery") || !strings.Contains(joined, "idempotency_key_conflict") {
			t.Fatalf("expected explicit operator-visible conflict warning log, got: %s", joined)
		}
	})
}

func TestGrokBotCrashBeforeSendRecoversExactRouteOnce(t *testing.T) {
	mock := newGrokHubMock(t)
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	now := time.Date(2027, 1, 1, 14, 10, 0, 0, time.UTC)

	driver := &fakeGrokDriver{
		sendResult: &GrokSendResult{
			Text:          "persisted before network write",
			BeforeKeys:    []string{"cbs0"},
			DeliveredKeys: []string{"cbs1"},
		},
	}

	h1 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h1.nowFn = func() time.Time { return now }
	h1.mu.Lock()
	h1.state.PeerID = testGrokHostID
	h1.state.HubSendIdempotency = true
	h1.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
	h1.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h1.mu.Unlock()

	ctx, cancel := context.WithCancel(context.Background())
	// Cancel context right after pre-send outbox saveState succeeds to simulate crash before network write.
	h1.saveStateFn = func(path string, st GrokBridgeState) error {
		if err := saveGrokBridgeState(path, st); err != nil {
			return err
		}
		if _, ok := st.PendingDeliveries["Grok Bot"]["cbs1"]; ok {
			cancel()
		}
		return nil
	}

	h1.processMessage(ctx, hub.Message{
		ID: 801, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:31", Text: "crash right before http send",
	})

	// 0 HTTP requests sent before crash.
	mock.mu.Lock()
	attemptsBeforeRestart := mock.sendAttempts
	mock.mu.Unlock()
	if attemptsBeforeRestart != 0 {
		t.Fatalf("expected 0 hub HTTP requests before crash, got %d", attemptsBeforeRestart)
	}

	// Boot brand-new host from persisted bridge-state.json.
	driver.mu.Lock()
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "cbs0", Text: "seed", Idx: 0},
		{Key: "cbs1", Text: "persisted before network write", Idx: 1},
	}
	driver.mu.Unlock()

	h2 := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h2.nowFn = func() time.Time { return now }
	h2.mu.Lock()
	h2.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h2.mu.Unlock()

	h2.SeedActiveBot(context.Background())
	if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
		t.Fatalf("post-crash PollFollowups sent=%d, want 1", sent)
	}
	now = now.Add(20 * time.Millisecond)
	if sent := h2.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("second PollFollowups sent=%d, want 0", sent)
	}

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 1 {
		t.Fatalf("expected exactly 1 recovered message, got %d: %v", len(sends), sends)
	}
	if sends[0]["room_id"] != "task:31" || sends[0]["reply_to_id"] != float64(801) || sends[0]["to_id"] != "human-1" || sends[0]["text"] != "persisted before network write" {
		t.Fatalf("recovered payload mismatch: %v", sends[0])
	}
}

func TestGrokBotPreSendSaveStateFailureFailsClosed(t *testing.T) {
	mock := newGrokHubMock(t)
	driver := &fakeGrokDriver{}
	h := newGrokTestHost(t, mock, driver)

	now := time.Date(2027, 1, 1, 14, 20, 0, 0, time.UTC)
	h.nowFn = func() time.Time { return now }

	var logs []string
	var logMu sync.Mutex
	h.Logger = func(msg string) {
		logMu.Lock()
		logs = append(logs, msg)
		logMu.Unlock()
	}

	// Seed bot and remember route before injecting disk write failure.
	driver.snapshotRows = []GrokAssistantRow{{Key: "fc0", Text: "seed", Idx: 0}}
	h.SeedActiveBot(context.Background())
	h.rememberHumanRoute("Grok Bot", "human-1", "task:31", testGrokChildID)

	// Inject saveState failure (simulating full disk / unwritable state dir).
	h.saveStateFn = func(path string, st GrokBridgeState) error {
		return errors.New("injected disk full error")
	}

	// 1. Direct turn reply -> must fail closed with 0 HTTP sends.
	driver.sendResult = &GrokSendResult{
		Text:          "must not send without outbox",
		BeforeKeys:    []string{"fc0"},
		DeliveredKeys: []string{"fc1"},
	}
	h.processMessage(context.Background(), hub.Message{
		ID: 811, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:31", Text: "direct turn with unwritable disk",
	})

	// 2. Streamed bubble -> must fail closed with 0 HTTP sends.
	driver.sendFn = func(ctx context.Context, botName, prompt string, opts GrokSendOptions) (*GrokSendResult, error) {
		opts.OnBubble("fc2", "streamed bubble must not send", nil)
		return &GrokSendResult{
			Text:          "streamed bubble must not send",
			BeforeKeys:    []string{"fc0"},
			DeliveredKeys: []string{"fc2"},
		}, nil
	}
	h.processMessage(context.Background(), hub.Message{
		ID: 812, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
		RoomID: "task:31", Text: "streamed turn with unwritable disk",
	})

	// 3. Follow-up poll -> must fail closed with 0 HTTP sends.
	driver.sendFn = nil
	driver.snapshotRows = []GrokAssistantRow{
		{Key: "fc0", Text: "seed", Idx: 0},
		{Key: "fc3", Text: "followup must not send", Idx: 1},
	}
	_ = h.PollFollowups(context.Background(), 10*time.Millisecond)
	now = now.Add(20 * time.Millisecond)
	if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
		t.Fatalf("followup with failed pre-send saveState should send 0, got %d", sent)
	}

	mock.mu.Lock()
	totalAttempts := mock.sendAttempts
	mock.mu.Unlock()
	if totalAttempts != 0 {
		t.Fatalf("pre-send saveState failure must fail closed with 0 HTTP /send-message requests, got %d", totalAttempts)
	}
	if len(h.PendingDeliveriesSnapshot()) != 0 {
		t.Fatalf("failed pre-send staging must roll back in-memory PendingDeliveries: %v", h.PendingDeliveriesSnapshot())
	}

	logMu.Lock()
	joined := strings.Join(logs, "\n")
	logMu.Unlock()
	if !strings.Contains(joined, "CRITICAL: refusing to send") {
		t.Fatalf("expected explicit fail-closed CRITICAL log, got: %s", joined)
	}
}

func TestGrokBotHTTP500AfterCommitIdempotentVsLegacyUnknownVisibility(t *testing.T) {
	t.Run("idempotent hub: HTTP 500 AFTER commit safely retries same idempotency_key -> duplicate:true, 1 committed msg", func(t *testing.T) {
		mock := newGrokHubMock(t)
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "committed before 500",
				BeforeKeys:    []string{"p500_0"},
				DeliveredKeys: []string{"p500_1"},
			},
		}
		h := newGrokTestHost(t, mock, driver)
		now := time.Date(2027, 1, 1, 14, 30, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		// Hub commits attempt 1 to DB/idempotency store, then returns HTTP 500!
		mock.mu.Lock()
		mock.sendFailAfterCommitFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 821, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "trigger post-commit 500 on idempotent hub",
		})

		// Because hub supports idempotency, entry stays in PendingDeliveries (NOT UnknownDeliveries) with same key.
		pending := h.PendingDeliveriesSnapshot()["Grok Bot"]["p500_1"]
		if pending.IdempotencyKey == "" || h.UnknownDeliveryCount() != 0 {
			t.Fatalf("expected pending with idempotency_key and 0 unknown, pending=%+v unknown=%d", pending, h.UnknownDeliveryCount())
		}

		// Retry via PollFollowups -> sends exact same idempotency_key -> hub returns duplicate:true!
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "p500_0", Text: "seed", Idx: 0},
			{Key: "p500_1", Text: "committed before 500", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 1 {
			t.Fatalf("idempotent retry after post-commit 500 sent=%d, want 1", sent)
		}
		now = now.Add(20 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("post-recovery PollFollowups resent=%d, want 0", sent)
		}

		_, _, _, sends, _, _, _ := mock.snapshot()
		mock.mu.Lock()
		dupReplays := mock.duplicateReplays
		attempts := mock.sendAttempts
		mock.mu.Unlock()
		if len(sends) != 1 || dupReplays != 1 || attempts != 2 {
			t.Fatalf("expected 1 unique committed message across 2 attempts (1 duplicate replay), got sends=%d dupReplays=%d attempts=%d",
				len(sends), dupReplays, attempts)
		}
		if sends[0]["room_id"] != "task:31" || sends[0]["reply_to_id"] != float64(821) {
			t.Fatalf("committed payload wrong: %v", sends[0])
		}
		if len(h.PendingDeliveriesSnapshot()) != 0 || h.UnknownDeliveryCount() != 0 {
			t.Fatalf("expected clean state after replay, pending=%v unknown=%d", h.PendingDeliveriesSnapshot(), h.UnknownDeliveryCount())
		}
	})

	t.Run("legacy non-idempotent hub: HTTP 500 transitions to operator-visible UnknownDeliveries without duplicating", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.legacyNoIdempotency = true
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "legacy hub post-commit 500",
				BeforeKeys:    []string{"l500_0"},
				DeliveredKeys: []string{"l500_1"},
			},
		}
		h := newGrokTestHost(t, mock, driver)
		now := time.Date(2027, 1, 1, 14, 35, 0, 0, time.UTC)
		h.nowFn = func() time.Time { return now }

		var logs []string
		var logMu sync.Mutex
		h.Logger = func(msg string) {
			logMu.Lock()
			logs = append(logs, msg)
			logMu.Unlock()
		}

		// Legacy hub commits and returns HTTP 500.
		mock.mu.Lock()
		mock.sendFailAfterCommitFn = func(attempt int, body map[string]any) int {
			if attempt == 1 {
				return http.StatusInternalServerError
			}
			return 0
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 822, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "legacy 500 question",
		})

		if h.UnknownDeliveryCount() != 1 || len(h.PendingDeliveriesSnapshot()) != 0 {
			t.Fatalf("legacy 500 should record UnknownDelivery (no blind retry): unknown=%d pending=%v",
				h.UnknownDeliveryCount(), h.PendingDeliveriesSnapshot())
		}
		unk := h.UnknownDeliveriesSnapshot()["Grok Bot"]["l500_1"]
		if unk.Reason != "ambiguous_legacy_hub" || unk.RoomID != "task:31" || unk.ReplyToID != 822 {
			t.Fatalf("unexpected legacy UnknownDelivery record: %+v", unk)
		}

		logMu.Lock()
		joined := strings.Join(logs, "\n")
		logMu.Unlock()
		if !strings.Contains(joined, "WARNING: unknown delivery") || !strings.Contains(joined, "ambiguous_legacy_hub") || !strings.Contains(joined, "unknown_count=1") {
			t.Fatalf("expected explicit operator-visible warning log, got: %s", joined)
		}

		// PollFollowups must NEVER blindly duplicate-send on legacy hub.
		driver.snapshotRows = []GrokAssistantRow{
			{Key: "l500_0", Text: "seed", Idx: 0},
			{Key: "l500_1", Text: "legacy hub post-commit 500", Idx: 1},
		}
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("legacy unknown delivery must not be blind-resent: sent=%d", sent)
		}
		now = now.Add(30 * time.Millisecond)
		if sent := h.PollFollowups(context.Background(), 10*time.Millisecond); sent != 0 {
			t.Fatalf("legacy unknown delivery must not be blind-resent (pass 2): sent=%d", sent)
		}
		_, _, _, sends, _, _, _ := mock.snapshot()
		if len(sends) != 1 {
			t.Fatalf("expected 1 committed message (no blind duplicate on legacy hub), got %d", len(sends))
		}
	})

	t.Run("legacy non-idempotent hub: post-write timeout transitions to operator-visible UnknownDeliveries", func(t *testing.T) {
		mock := newGrokHubMock(t)
		mock.legacyNoIdempotency = true
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		hc.HTTP = &http.Client{Timeout: 45 * time.Millisecond}

		now := time.Date(2027, 1, 1, 14, 40, 0, 0, time.UTC)
		driver := &fakeGrokDriver{
			sendResult: &GrokSendResult{
				Text:          "legacy hub post-write timeout",
				BeforeKeys:    []string{"lto0"},
				DeliveredKeys: []string{"lto1"},
			},
		}
		h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h.nowFn = func() time.Time { return now }
		h.mu.Lock()
		h.state.PeerID = testGrokHostID
		h.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
		h.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h.mu.Unlock()

		var logs []string
		var logMu sync.Mutex
		h.Logger = func(msg string) {
			logMu.Lock()
			logs = append(logs, msg)
			logMu.Unlock()
		}

		handlerDone := make(chan struct{}, 1)
		mock.mu.Lock()
		mock.sendAfterCommitFn = func(attempt int, body map[string]any) {
			if attempt == 1 {
				time.Sleep(150 * time.Millisecond)
				select {
				case handlerDone <- struct{}{}:
				default:
				}
			}
		}
		mock.mu.Unlock()

		h.processMessage(context.Background(), hub.Message{
			ID: 823, FromID: "human-1", FromKind: "human", ToID: testGrokChildID,
			RoomID: "task:31", Text: "legacy timeout question",
		})
		select {
		case <-handlerDone:
		case <-time.After(2 * time.Second):
			t.Fatal("mock server handler did not finish")
		}

		if h.UnknownDeliveryCount() != 1 || len(h.PendingDeliveriesSnapshot()) != 0 {
			t.Fatalf("legacy timeout should record UnknownDelivery: unknown=%d pending=%v",
				h.UnknownDeliveryCount(), h.PendingDeliveriesSnapshot())
		}
		logMu.Lock()
		joined := strings.Join(logs, "\n")
		logMu.Unlock()
		if !strings.Contains(joined, "WARNING: unknown delivery") || !strings.Contains(joined, "ambiguous_legacy_hub") {
			t.Fatalf("expected explicit operator-visible warning log, got: %s", joined)
		}
	})
}

func TestGrokBotSaveStateSerializedPreSendOutboxNotClobbered(t *testing.T) {
	type writeObs struct {
		rev        uint64
		hasPending bool
		idemKey    string
	}

	waitForCondition := func(t *testing.T, desc string, cond func() bool) {
		t.Helper()
		deadline := time.Now().Add(3 * time.Second)
		for time.Now().Before(deadline) {
			if cond() {
				return
			}
			time.Sleep(1 * time.Millisecond)
		}
		t.Fatalf("timed out waiting for %s", desc)
	}

	t.Run("older saveState paused mid-write cannot clobber concurrent stageAndPersistPendingDelivery", func(t *testing.T) {
		mock := newGrokHubMock(t)
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		driver := &fakeGrokDriver{}
		now := time.Date(2027, 1, 1, 15, 0, 0, 0, time.UTC)

		h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h.nowFn = func() time.Time { return now }
		h.mu.Lock()
		h.state.PeerID = testGrokHostID
		h.state.HubSendIdempotency = true
		h.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
		h.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
		h.stateRev++
		h.mu.Unlock()
		h.recordHumanTurn("Grok Bot", "human-1", "task:31", testGrokChildID)

		aInWrite := make(chan struct{})
		releaseA := make(chan struct{})
		var obsMu sync.Mutex
		var obs []writeObs
		callIdx := 0

		h.mu.Lock()
		h.saveWriteHook = func(rev uint64, data []byte) error {
			var st GrokBridgeState
			if err := json.Unmarshal(data, &st); err != nil {
				return err
			}
			rec, ok := st.PendingDeliveries["Grok Bot"]["p1"]
			obsMu.Lock()
			idx := callIdx
			callIdx++
			obs = append(obs, writeObs{rev: rev, hasPending: ok, idemKey: rec.IdempotencyKey})
			obsMu.Unlock()
			if idx == 0 {
				close(aInWrite)
				<-releaseA
			}
			return nil
		}
		h.mu.Unlock()

		// Goroutine A starts saveState() on older state (before B stages outbox) and pauses mid-write.
		aErrCh := make(chan error, 1)
		go func() {
			aErrCh <- h.saveState()
		}()
		select {
		case <-aInWrite:
		case <-time.After(3 * time.Second):
			t.Fatal("goroutine A did not enter saveWriteHook")
		}

		// Concurrently, Goroutine B stages pending outbox entry p1 and calls saveState() (blocked on saveMu).
		type stageResult struct {
			rec GrokPendingDelivery
			err error
		}
		bDone := make(chan stageResult, 1)
		go func() {
			rec, err := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
				BotName:       "Grok Bot",
				RowKey:        "p1",
				RowKeys:       []string{"p1"},
				FromID:        testGrokChildID,
				ToID:          "human-1",
				RoomID:        "task:31",
				ReplyToID:     801,
				Text:          "must survive concurrent older saveState",
				TurnMessageID: 801,
			}, nil)
			bDone <- stageResult{rec: rec, err: err}
		}()

		// Confirm B finished mutating h.state under h.mu (not blocked by A's disk write) and is waiting on saveMu.
		waitForCondition(t, "goroutine B to stage p1 in memory", func() bool {
			return h.PendingDeliveriesSnapshot()["Grok Bot"]["p1"].IdempotencyKey != ""
		})
		select {
		case res := <-bDone:
			t.Fatalf("goroutine B completed saveState before goroutine A released saveMu: %+v", res)
		default:
		}

		// Release A's write barrier and wait for both A and B to finish.
		close(releaseA)
		if err := <-aErrCh; err != nil {
			t.Fatalf("goroutine A saveState failed: %v", err)
		}
		bRes := <-bDone
		if bRes.err != nil {
			t.Fatalf("goroutine B stageAndPersistPendingDelivery failed: %v", bRes.err)
		}
		if bRes.rec.IdempotencyKey == "" {
			t.Fatal("expected non-empty IdempotencyKey from stageAndPersistPendingDelivery")
		}

		obsMu.Lock()
		gotObs := append([]writeObs(nil), obs...)
		obsMu.Unlock()
		if len(gotObs) != 2 {
			t.Fatalf("expected 2 serialized writes, got %d: %+v", len(gotObs), gotObs)
		}
		if !(gotObs[0].rev < gotObs[1].rev) {
			t.Fatalf("expected strictly increasing write revs, got %+v", gotObs)
		}
		if gotObs[0].hasPending || !gotObs[1].hasPending || gotObs[1].idemKey != bRes.rec.IdempotencyKey {
			t.Fatalf("unexpected write order/contents: %+v (want p1 key=%q on write 2)", gotObs, bRes.rec.IdempotencyKey)
		}

		// Reload bridge-state.json into a fresh host -> B's pending outbox must be intact on disk.
		reloaded := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		got := reloaded.PendingDeliveriesSnapshot()["Grok Bot"]["p1"]
		if got.IdempotencyKey != bRes.rec.IdempotencyKey || got.RoomID != "task:31" || got.ReplyToID != 801 || got.Text != "must survive concurrent older saveState" {
			t.Fatalf("reloaded disk state clobbered or corrupted B's outbox: got %+v, want key=%q room=task:31 reply_to=801",
				got, bRes.rec.IdempotencyKey)
		}
	})

	t.Run("reverse interleaving: B acquires saveMu first, then A runs saveState -> disk monotonically preserves B outbox", func(t *testing.T) {
		mock := newGrokHubMock(t)
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		driver := &fakeGrokDriver{}
		now := time.Date(2027, 1, 1, 15, 5, 0, 0, time.UTC)

		h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h.nowFn = func() time.Time { return now }
		h.recordHumanTurn("Grok Bot", "human-1", "task:31", testGrokChildID)

		bInWrite := make(chan struct{})
		releaseB := make(chan struct{})
		var obsMu sync.Mutex
		var obs []writeObs
		callIdx := 0

		h.mu.Lock()
		h.saveWriteHook = func(rev uint64, data []byte) error {
			var st GrokBridgeState
			if err := json.Unmarshal(data, &st); err != nil {
				return err
			}
			rec, ok := st.PendingDeliveries["Grok Bot"]["p2"]
			obsMu.Lock()
			idx := callIdx
			callIdx++
			obs = append(obs, writeObs{rev: rev, hasPending: ok, idemKey: rec.IdempotencyKey})
			obsMu.Unlock()
			if idx == 0 {
				close(bInWrite)
				<-releaseB
			}
			return nil
		}
		h.mu.Unlock()

		// Goroutine A is spawned before B mutates, waiting on a pre-saveMu gate so B wins saveMu first.
		allowACall := make(chan struct{})
		aCalling := make(chan struct{})
		aErrCh := make(chan error, 1)
		go func() {
			<-allowACall
			close(aCalling)
			aErrCh <- h.saveState()
		}()

		// Goroutine B mutates state, stages p2, acquires saveMu first, and pauses mid-write.
		type stageResult struct {
			rec GrokPendingDelivery
			err error
		}
		bDone := make(chan stageResult, 1)
		go func() {
			rec, err := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
				BotName:       "Grok Bot",
				RowKey:        "p2",
				RowKeys:       []string{"p2"},
				FromID:        testGrokChildID,
				ToID:          "human-1",
				RoomID:        "task:31",
				ReplyToID:     801,
				Text:          "reverse interleaving outbox entry",
				TurnMessageID: 801,
			}, nil)
			bDone <- stageResult{rec: rec, err: err}
		}()

		select {
		case <-bInWrite:
		case <-time.After(3 * time.Second):
			t.Fatal("goroutine B did not enter saveWriteHook")
		}

		// Let A enter saveState() while B holds saveMu -> A must wait for B and then snapshot LATEST state.
		close(allowACall)
		<-aCalling
		select {
		case err := <-aErrCh:
			t.Fatalf("goroutine A returned before goroutine B released saveMu: %v", err)
		default:
		}

		close(releaseB)
		bRes := <-bDone
		if bRes.err != nil {
			t.Fatalf("goroutine B failed: %v", bRes.err)
		}
		if err := <-aErrCh; err != nil {
			t.Fatalf("goroutine A failed: %v", err)
		}

		obsMu.Lock()
		gotObs := append([]writeObs(nil), obs...)
		obsMu.Unlock()
		if len(gotObs) != 2 {
			t.Fatalf("expected 2 serialized writes, got %d: %+v", len(gotObs), gotObs)
		}
		if gotObs[1].rev < gotObs[0].rev || !gotObs[0].hasPending || !gotObs[1].hasPending || gotObs[1].idemKey != bRes.rec.IdempotencyKey {
			t.Fatalf("goroutine A regressed disk or dropped p2 outbox: %+v", gotObs)
		}

		reloaded := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		got := reloaded.PendingDeliveriesSnapshot()["Grok Bot"]["p2"]
		if got.IdempotencyKey != bRes.rec.IdempotencyKey || got.RoomID != "task:31" || got.ReplyToID != 801 || got.Text != "reverse interleaving outbox entry" {
			t.Fatalf("reloaded disk state missing p2 outbox after reverse interleaving: got %+v", got)
		}
	})

	t.Run("write failure does not advance lastSavedRev and fails closed cleanly", func(t *testing.T) {
		mock := newGrokHubMock(t)
		dir := t.TempDir()
		hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
		driver := &fakeGrokDriver{}
		h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
		h.recordHumanTurn("Grok Bot", "human-1", "task:31", testGrokChildID)
		if err := h.saveState(); err != nil {
			t.Fatalf("initial saveState failed: %v", err)
		}
		h.saveMu.Lock()
		revBefore := h.lastSavedRev
		h.saveMu.Unlock()
		if revBefore == 0 {
			t.Fatal("expected initial lastSavedRev > 0")
		}

		h.mu.Lock()
		h.saveWriteHook = func(rev uint64, data []byte) error {
			return errors.New("injected atomic write failure")
		}
		h.mu.Unlock()

		_, err := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
			BotName:       "Grok Bot",
			RowKey:        "pfail",
			RowKeys:       []string{"pfail"},
			FromID:        testGrokChildID,
			ToID:          "human-1",
			RoomID:        "task:31",
			ReplyToID:     801,
			Text:          "should fail closed",
			TurnMessageID: 801,
		}, nil)
		if err == nil {
			t.Fatal("expected stageAndPersistPendingDelivery error on saveWriteHook failure")
		}

		h.saveMu.Lock()
		revAfterFail := h.lastSavedRev
		h.saveMu.Unlock()
		if revAfterFail != revBefore {
			t.Fatalf("failed saveState must NOT advance lastSavedRev: before=%d after=%d", revBefore, revAfterFail)
		}
		if len(h.PendingDeliveriesSnapshot()) != 0 {
			t.Fatalf("failed staging must roll back pending deliveries: %v", h.PendingDeliveriesSnapshot())
		}

		// Clear hook and confirm subsequent save succeeds and advances lastSavedRev.
		h.mu.Lock()
		h.saveWriteHook = nil
		h.mu.Unlock()
		if err := h.saveState(); err != nil {
			t.Fatalf("recovery saveState failed: %v", err)
		}
		h.saveMu.Lock()
		revAfterRecover := h.lastSavedRev
		h.saveMu.Unlock()
		if revAfterRecover <= revBefore {
			t.Fatalf("expected lastSavedRev to advance after recovery save: before=%d after=%d", revBefore, revAfterRecover)
		}
	})
}

func TestGrokBotSaveStatePostCommitDoesNotResurrectStalePending(t *testing.T) {
	type writeObs struct {
		rev          uint64
		hasPending   bool
		hasDelivered bool
	}

	mock := newGrokHubMock(t)
	dir := t.TempDir()
	hc := hub.New(config.Config{BrokerURL: mock.server.URL, BrokerAuth: "tok", Name: "GrokBot", StateDir: dir})
	driver := &fakeGrokDriver{}
	now := time.Date(2027, 1, 1, 15, 10, 0, 0, time.UTC)

	h := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	h.nowFn = func() time.Time { return now }
	h.mu.Lock()
	h.state.PeerID = testGrokHostID
	h.state.HubSendIdempotency = true
	h.state.Agents = []hub.AgentSpec{{ID: "grokbot:Grok Bot", Name: "Grok Bot"}}
	h.served[testGrokChildID] = hub.ServedPeer{ID: testGrokChildID, Alias: "그록봇", AgentID: "grokbot:Grok Bot"}
	h.stateRev++
	h.mu.Unlock()

	// Stage pending entry P ("r1") durably onto disk first.
	staged, err := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
		BotName:       "Grok Bot",
		RowKey:        "r1",
		RowKeys:       []string{"r1"},
		FromID:        testGrokChildID,
		ToID:          "human-1",
		RoomID:        "task:31",
		ReplyToID:     801,
		Text:          "committed reply must not resurrect stale pending",
		TurnMessageID: 801,
	}, []string{"r1"})
	if err != nil {
		t.Fatalf("stageAndPersistPendingDelivery failed: %v", err)
	}
	if staged.IdempotencyKey == "" {
		t.Fatal("expected staged pending entry to have non-empty IdempotencyKey")
	}

	containsKey := func(keys []string, want string) bool {
		for _, k := range keys {
			if k == want {
				return true
			}
		}
		return false
	}

	aInWrite := make(chan struct{})
	releaseA := make(chan struct{})
	var obsMu sync.Mutex
	var obs []writeObs
	callIdx := 0

	h.mu.Lock()
	h.saveWriteHook = func(rev uint64, data []byte) error {
		var st GrokBridgeState
		if err := json.Unmarshal(data, &st); err != nil {
			return err
		}
		_, hasPending := st.PendingDeliveries["Grok Bot"]["r1"]
		hasDelivered := containsKey(st.DeliveredKeys["Grok Bot"], "r1")
		obsMu.Lock()
		idx := callIdx
		callIdx++
		obs = append(obs, writeObs{rev: rev, hasPending: hasPending, hasDelivered: hasDelivered})
		obsMu.Unlock()
		if idx == 0 {
			close(aInWrite)
			<-releaseA
		}
		return nil
	}
	h.mu.Unlock()

	// Goroutine A starts a concurrent saveState() while P ("r1") is still pending and pauses mid-write.
	aErrCh := make(chan error, 1)
	go func() {
		aErrCh <- h.saveState()
	}()
	select {
	case <-aInWrite:
	case <-time.After(3 * time.Second):
		t.Fatal("goroutine A did not enter saveWriteHook")
	}

	// Concurrently, Goroutine B commits P against the hub, clears PendingDeliveries, adds r1 to DeliveredKeys,
	// and calls saveState() (blocked on saveMu until A finishes).
	type commitResult struct {
		delivered bool
		err       error
	}
	bDone := make(chan commitResult, 1)
	go func() {
		delivered, sendErr := h.executeStagedPendingDelivery(context.Background(), staged, []string{"r1"}, "post-commit save race test")
		bDone <- commitResult{delivered: delivered, err: sendErr}
	}()

	// Wait until B has committed in memory (removed P from PendingDeliveries) and is waiting on saveMu.
	deadline := time.Now().Add(3 * time.Second)
	for len(h.PendingDeliveriesSnapshot()) != 0 {
		if time.Now().After(deadline) {
			t.Fatal("timed out waiting for goroutine B to commit P in memory")
		}
		time.Sleep(1 * time.Millisecond)
	}
	select {
	case res := <-bDone:
		t.Fatalf("goroutine B returned before goroutine A released saveMu: %+v", res)
	default:
	}

	// Release A's barrier and wait for both goroutines to complete.
	close(releaseA)
	if err := <-aErrCh; err != nil {
		t.Fatalf("goroutine A saveState failed: %v", err)
	}
	bRes := <-bDone
	if !bRes.delivered || bRes.err != nil {
		t.Fatalf("goroutine B commit failed: delivered=%v err=%v", bRes.delivered, bRes.err)
	}

	obsMu.Lock()
	gotObs := append([]writeObs(nil), obs...)
	obsMu.Unlock()
	if len(gotObs) != 2 {
		t.Fatalf("expected 2 serialized writes, got %d: %+v", len(gotObs), gotObs)
	}
	if !(gotObs[0].rev < gotObs[1].rev) {
		t.Fatalf("expected strictly increasing write revs, got %+v", gotObs)
	}
	if !gotObs[0].hasPending || gotObs[0].hasDelivered {
		t.Fatalf("expected write 1 (A) to capture pre-commit pending state, got %+v", gotObs[0])
	}
	if gotObs[1].hasPending || !gotObs[1].hasDelivered {
		t.Fatalf("expected write 2 (B) to persist post-commit delivered state, got %+v", gotObs[1])
	}

	// Reload bridge-state.json into a fresh host -> P must NOT be resurrected and r1 MUST be in DeliveredKeys.
	reloaded := NewDynamicGrokBotHost(hc, driver, "GrokBot")
	if len(reloaded.PendingDeliveriesSnapshot()) != 0 {
		t.Fatalf("stale pending delivery P was resurrected on disk: %+v", reloaded.PendingDeliveriesSnapshot())
	}
	reloaded.mu.RLock()
	reloadedDelivered := append([]string(nil), reloaded.state.DeliveredKeys["Grok Bot"]...)
	reloaded.mu.RUnlock()
	if !containsKey(reloadedDelivered, "r1") {
		t.Fatalf("expected r1 in reloaded DeliveredKeys, got %v", reloadedDelivered)
	}
	if reloaded.UnknownDeliveryCount() != 0 {
		t.Fatalf("expected 0 unknown deliveries, got %d", reloaded.UnknownDeliveryCount())
	}

	_, _, _, sends, _, _, _ := mock.snapshot()
	if len(sends) != 1 || sends[0]["idempotency_key"] != staged.IdempotencyKey {
		t.Fatalf("expected exactly 1 committed hub message with idempotency_key=%q, got %v", staged.IdempotencyKey, sends)
	}
}
