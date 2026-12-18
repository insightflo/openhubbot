package connect

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
)

const (
	envACPWantHelper = "GO_WANT_ACP_HELPER_PROCESS"
	envACPHelperMode = "ACP_HELPER_MODE"
	envACPHelperLog  = "ACP_HELPER_LOG_FILE"
)

// TestACPHelperProcess acts as a deterministic mock ACP stdio server when
// invoked as a subprocess by ACP tests with GO_WANT_ACP_HELPER_PROCESS=1.
func TestACPHelperProcess(t *testing.T) {
	if os.Getenv(envACPWantHelper) != "1" {
		return
	}
	os.Exit(runMockACPServer())
}

type mockACPLogEntry struct {
	PID    int             `json:"pid"`
	Method string          `json:"method,omitempty"`
	ID     json.RawMessage `json:"id,omitempty"`
	Params json.RawMessage `json:"params,omitempty"`
	Result json.RawMessage `json:"result,omitempty"`
	Error  json.RawMessage `json:"error,omitempty"`
}

func runMockACPServer() int {
	mode := strings.TrimSpace(os.Getenv(envACPHelperMode))
	if mode == "" {
		mode = "default"
	}
	logPath := strings.TrimSpace(os.Getenv(envACPHelperLog))
	pid := os.Getpid()

	var logMu sync.Mutex
	appendLog := func(entry mockACPLogEntry) {
		if logPath == "" {
			return
		}
		entry.PID = pid
		b, err := json.Marshal(entry)
		if err != nil {
			return
		}
		logMu.Lock()
		defer logMu.Unlock()
		f, err := os.OpenFile(logPath, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0600)
		if err != nil {
			return
		}
		_, _ = f.Write(append(b, '\n'))
		_ = f.Close()
	}

	var outMu sync.Mutex
	writeLine := func(line string) {
		outMu.Lock()
		_, _ = fmt.Fprintln(os.Stdout, line)
		outMu.Unlock()
	}
	writeJSON := func(v any) {
		b, err := json.Marshal(v)
		if err != nil {
			return
		}
		writeLine(string(b))
	}

	if mode == "stray_and_updates" {
		writeLine("mock-acp-banner: booting up (non-json stdout)")
		writeLine("{not valid json")
		_, _ = fmt.Fprintln(os.Stderr, "mock-acp stderr startup notice")
	}

	var stateMu sync.Mutex
	sessionSeq := 0
	serverReqSeq := 9000
	pendingServerResp := make(map[string]chan acpIncomingMessage)
	cancelWaiters := make(map[string]chan struct{})

	registerServerResp := func(idStr string) chan acpIncomingMessage {
		stateMu.Lock()
		ch := make(chan acpIncomingMessage, 1)
		pendingServerResp[idStr] = ch
		stateMu.Unlock()
		return ch
	}

	reader := bufio.NewReaderSize(os.Stdin, 64*1024)
	var wg sync.WaitGroup

	for {
		rawLine, err := reader.ReadBytes('\n')
		trimmed := strings.TrimSpace(string(rawLine))
		if trimmed != "" {
			var msg acpIncomingMessage
			if uErr := json.Unmarshal([]byte(trimmed), &msg); uErr == nil {
				if msg.Method == "" && hasRPCID(msg.ID) {
					// Response to a server-to-client request.
					appendLog(mockACPLogEntry{
						ID:     msg.ID,
						Result: msg.Result,
						Error:  mustRaw(msg.Error),
					})
					idKey := strings.TrimSpace(string(msg.ID))
					stateMu.Lock()
					ch := pendingServerResp[idKey]
					delete(pendingServerResp, idKey)
					stateMu.Unlock()
					if ch != nil {
						ch <- msg
					}
				} else {
					appendLog(mockACPLogEntry{
						Method: msg.Method,
						ID:     msg.ID,
						Params: msg.Params,
					})
					switch msg.Method {
					case "initialize":
						writeJSON(map[string]any{
							"jsonrpc": "2.0",
							"id":      msg.ID,
							"result": map[string]any{
								"protocolVersion": 1,
								"agentInfo": map[string]any{
									"name":    "mock-acp",
									"version": "1.0.0",
								},
							},
						})
					case "session/new":
						stateMu.Lock()
						sessionSeq++
						sid := fmt.Sprintf("sess-%d-%d", pid, sessionSeq)
						stateMu.Unlock()
						writeJSON(map[string]any{
							"jsonrpc": "2.0",
							"id":      msg.ID,
							"result": map[string]any{
								"sessionId": sid,
							},
						})
					case "session/cancel":
						var p map[string]any
						_ = json.Unmarshal(msg.Params, &p)
						sid := extractStringField(p, "sessionId", "session_id")
						stateMu.Lock()
						ch := cancelWaiters[sid]
						delete(cancelWaiters, sid)
						stateMu.Unlock()
						if ch != nil {
							close(ch)
						}
					case "session/prompt":
						var p struct {
							SessionID string `json:"sessionId"`
							Prompt    []struct {
								Type string `json:"type"`
								Text string `json:"text"`
							} `json:"prompt"`
						}
						_ = json.Unmarshal(msg.Params, &p)
						promptText := ""
						for _, part := range p.Prompt {
							promptText += part.Text
						}

						switch mode {
						case "stray_and_updates":
							if strings.Contains(promptText, "FALLBACK_RESULT") {
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      msg.ID,
									"result": map[string]any{
										"stopReason": "end_turn",
										"text":       "fallback-result-text:" + p.SessionID,
									},
								})
								break
							}
							// Run in goroutine so stdin loop can receive client's -32601 reply.
							wg.Add(1)
							go func(reqID json.RawMessage, sid, text string) {
								defer wg.Done()
								writeLine("stray progress line before updates")
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "agent_thought_chunk",
											"content":       map[string]any{"type": "text", "text": "planning response"},
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "tool_call",
											"title":         "read_file",
											"status":        "running",
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "tool_call_update",
											"title":         "read_file",
											"status":        "completed",
										},
									},
								})
								// Send unknown server->client request and verify client replies -32601.
								stateMu.Lock()
								serverReqSeq++
								unkID := serverReqSeq
								stateMu.Unlock()
								unkCh := registerServerResp(fmt.Sprintf("%d", unkID))
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      unkID,
									"method":  "custom/unknown_method",
									"params":  map[string]any{"hello": "world"},
								})
								unkResp := <-unkCh
								unkCode := 0
								if unkResp.Error != nil {
									unkCode = unkResp.Error.Code
								}
								// Emit nested agent_message_chunk AND flat agent_message_chunk.
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "agent_message_chunk",
											"content":       map[string]any{"type": "text", "text": "nested-part:"},
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId":     sid,
										"sessionUpdate": "agent_message_chunk",
										"text":          fmt.Sprintf("flat-part:unk=%d:%s", unkCode, text),
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      reqID,
									"result":  map[string]any{"stopReason": "end_turn"},
								})
							}(msg.ID, p.SessionID, promptText)

						case "permission_relay":
							wg.Add(1)
							go func(reqID json.RawMessage, sid string) {
								defer wg.Done()
								stateMu.Lock()
								serverReqSeq++
								permID := serverReqSeq
								serverReqSeq++
								unknownID := serverReqSeq
								stateMu.Unlock()
								permCh := registerServerResp(fmt.Sprintf("%d", permID))
								unknownCh := registerServerResp(fmt.Sprintf("%d", unknownID))
								options := []map[string]any{
									{"optionId": "opt_allow_once", "kind": "allow_once", "name": "Allow once"},
									{"optionId": "opt_allow_always", "kind": "allow_always", "name": "Allow always"},
									{"optionId": "opt_reject", "kind": "reject_once", "name": "Reject once"},
								}
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      permID,
									"method":  "session/request_permission",
									"params": map[string]any{
										"sessionId": sid,
										"title":     "Relayed permission test",
										"toolCall": map[string]any{
											"title": "mock_write_file",
											"kind":  "write",
											"rawInput": map[string]any{
												"path":    "tmp/out.txt",
												"content": "hello",
											},
										},
										"options": options,
									},
								})
								// Interleave an unknown server request. A correct client answers it while
								// the human approval relay is still pending, proving the stdio reader loop
								// is not blocked behind the approval wait.
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      unknownID,
									"method":  "mock/unknown_during_permission",
									"params":  map[string]any{"probe": true},
								})

								unknownCode := 0
								select {
								case unknownResp := <-unknownCh:
									if unknownResp.Error != nil {
										unknownCode = unknownResp.Error.Code
									}
								case <-time.After(3 * time.Second):
								}

								var resp acpIncomingMessage
								select {
								case resp = <-permCh:
								case <-time.After(8 * time.Second):
									writeJSON(map[string]any{
										"jsonrpc": "2.0",
										"method":  "session/update",
										"params": map[string]any{
											"sessionId": sid,
											"update": map[string]any{
												"sessionUpdate": "agent_message_chunk",
												"content":       map[string]any{"type": "text", "text": "perm-relay:helper-timeout:"},
											},
										},
									})
									writeJSON(map[string]any{
										"jsonrpc": "2.0",
										"id":      reqID,
										"result":  map[string]any{"stopReason": "end_turn"},
									})
									return
								}
								var parsed struct {
									Outcome struct {
										Outcome  string `json:"outcome"`
										OptionID string `json:"optionId"`
									} `json:"outcome"`
								}
								_ = json.Unmarshal(resp.Result, &parsed)
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "agent_message_chunk",
											"content": map[string]any{
												"type": "text",
												"text": fmt.Sprintf("perm-relay:%s:%s:unk=%d", parsed.Outcome.Outcome, parsed.Outcome.OptionID, unknownCode),
											},
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      reqID,
									"result":  map[string]any{"stopReason": "end_turn"},
								})
							}(msg.ID, p.SessionID)

						case "permission", "permission_cancel_only":
							wg.Add(1)
							go func(reqID json.RawMessage, sid string, cancelOnly bool) {
								defer wg.Done()
								stateMu.Lock()
								serverReqSeq++
								permID := serverReqSeq
								stateMu.Unlock()
								permCh := registerServerResp(fmt.Sprintf("%d", permID))
								options := []map[string]any{
									{"optionId": "opt_allow", "kind": "allow_once", "name": "Allow once"},
									{"optionId": "opt_reject", "kind": "reject_once", "name": "Reject once"},
								}
								if cancelOnly {
									options = []map[string]any{
										{"optionId": "opt_allow", "kind": "allow_once", "name": "Allow once"},
									}
								}
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      permID,
									"method":  "session/request_permission",
									"params": map[string]any{
										"sessionId": sid,
										"options":   options,
									},
								})
								resp := <-permCh
								var parsed struct {
									Outcome struct {
										Outcome  string `json:"outcome"`
										OptionID string `json:"optionId"`
									} `json:"outcome"`
								}
								_ = json.Unmarshal(resp.Result, &parsed)
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "agent_message_chunk",
											"content": map[string]any{
												"type": "text",
												"text": fmt.Sprintf("perm:%s:%s", parsed.Outcome.Outcome, parsed.Outcome.OptionID),
											},
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      reqID,
									"result":  map[string]any{"stopReason": "end_turn"},
								})
							}(msg.ID, p.SessionID, mode == "permission_cancel_only")

						case "cancel_slow":
							wg.Add(1)
							go func(reqID json.RawMessage, sid string) {
								defer wg.Done()
								ch := make(chan struct{})
								stateMu.Lock()
								cancelWaiters[sid] = ch
								stateMu.Unlock()
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "tool_call",
											"title":         "slow_tool",
											"status":        "running",
										},
									},
								})
								select {
								case <-ch:
									writeJSON(map[string]any{
										"jsonrpc": "2.0",
										"id":      reqID,
										"result":  map[string]any{"stopReason": "cancelled"},
									})
								case <-time.After(10 * time.Second):
									writeJSON(map[string]any{
										"jsonrpc": "2.0",
										"id":      reqID,
										"result":  map[string]any{"stopReason": "timeout"},
									})
								}
							}(msg.ID, p.SessionID)

						default:
							wg.Add(1)
							go func(reqID json.RawMessage, sid, text string) {
								defer wg.Done()
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "tool_call",
											"title":         "echo_tool",
											"status":        "running",
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"method":  "session/update",
									"params": map[string]any{
										"sessionId": sid,
										"update": map[string]any{
											"sessionUpdate": "agent_message_chunk",
											"content": map[string]any{
												"type": "text",
												"text": fmt.Sprintf("[%s] %s", sid, text),
											},
										},
									},
								})
								writeJSON(map[string]any{
									"jsonrpc": "2.0",
									"id":      reqID,
									"result":  map[string]any{"stopReason": "end_turn"},
								})
							}(msg.ID, p.SessionID, promptText)
						}
					}
				}
			}
		}
		if err != nil {
			break
		}
	}
	wg.Wait()
	return 0
}

func mustRaw(v any) json.RawMessage {
	if v == nil {
		return nil
	}
	b, err := json.Marshal(v)
	if err != nil || string(b) == "null" {
		return nil
	}
	return b
}

func newHelperACPConfig(t *testing.T, mode, logPath string, autoApprove bool, state *StateStore, logger func(string)) ACPClientConfig {
	t.Helper()
	env := []string{
		envACPWantHelper + "=1",
		envACPHelperMode + "=" + mode,
	}
	if logPath != "" {
		env = append(env, envACPHelperLog+"="+logPath)
	}
	return ACPClientConfig{
		Command:     os.Args[0],
		Args:        []string{"-test.run=^TestACPHelperProcess$"},
		Cwd:         t.TempDir(),
		Env:         env,
		AutoApprove: autoApprove,
		State:       state,
		StateKey:    "acp-test",
		Logger:      logger,
	}
}

func readMockACPLog(t *testing.T, logPath string) []mockACPLogEntry {
	t.Helper()
	b, err := os.ReadFile(logPath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil
		}
		t.Fatalf("read mock acp log: %v", err)
	}
	var entries []mockACPLogEntry
	for _, line := range strings.Split(strings.TrimSpace(string(b)), "\n") {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		var e mockACPLogEntry
		if err := json.Unmarshal([]byte(line), &e); err != nil {
			t.Fatalf("unmarshal mock acp log line %q: %v", line, err)
		}
		entries = append(entries, e)
	}
	return entries
}

func waitForMockLogMethod(t *testing.T, logPath, method string, timeout time.Duration) mockACPLogEntry {
	t.Helper()
	deadline := time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		for _, e := range readMockACPLog(t, logPath) {
			if e.Method == method {
				return e
			}
		}
		time.Sleep(15 * time.Millisecond)
	}
	t.Fatalf("timed out waiting for mock ACP log method %q", method)
	return mockACPLogEntry{}
}

type acpApprovalTestHub struct {
	mu                sync.Mutex
	nextID            int64
	approvals         map[int64]map[string]any
	requests          []map[string]any
	createdCh         chan int64
	cancelCh          chan int64
	cancelPeerHeaders []string
}

func copyACPApprovalTestMap(src map[string]any) map[string]any {
	if src == nil {
		return nil
	}
	out := make(map[string]any, len(src))
	for k, v := range src {
		out[k] = v
	}
	return out
}

func newACPApprovalTestHub(t *testing.T) (*httptest.Server, *acpApprovalTestHub) {
	t.Helper()
	store := &acpApprovalTestHub{
		approvals: make(map[int64]map[string]any),
		createdCh: make(chan int64, 10),
		cancelCh:  make(chan int64, 10),
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path := r.URL.Path
		switch {
		case path == "/register" && r.Method == http.MethodPost:
			_ = json.NewEncoder(w).Encode(map[string]any{"id": "acp-relay-peer"})
		case path == "/approvals" && r.Method == http.MethodPost:
			// Force RequestApproval onto its canonical /api fallback in this
			// fixture, matching modern hub deployments.
			http.NotFound(w, r)
		case path == "/api/approvals" && r.Method == http.MethodPost:
			var body map[string]any
			if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
				http.Error(w, err.Error(), http.StatusBadRequest)
				return
			}
			store.mu.Lock()
			store.nextID++
			id := store.nextID
			approval := map[string]any{"id": id, "status": "pending", "selected_option": ""}
			store.approvals[id] = approval
			store.requests = append(store.requests, copyACPApprovalTestMap(body))
			snapshot := copyACPApprovalTestMap(approval)
			store.mu.Unlock()
			store.createdCh <- id
			w.WriteHeader(http.StatusCreated)
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": true, "approval": snapshot})
		case strings.HasPrefix(path, "/api/approvals/"):
			rest := strings.TrimPrefix(path, "/api/approvals/")
			if strings.HasSuffix(rest, "/cancel") {
				if r.Method != http.MethodPost {
					w.WriteHeader(http.StatusMethodNotAllowed)
					return
				}
				id, err := strconv.ParseInt(strings.TrimSuffix(rest, "/cancel"), 10, 64)
				if err != nil {
					http.NotFound(w, r)
					return
				}
				store.mu.Lock()
				approval, ok := store.approvals[id]
				if ok && approval["status"] == "pending" {
					approval["status"] = "cancelled"
					approval["decision_note"] = "requester_cancelled"
				}
				if ok {
					store.cancelPeerHeaders = append(store.cancelPeerHeaders, r.Header.Get("X-Peers-Id"))
				}
				snapshot := copyACPApprovalTestMap(approval)
				store.mu.Unlock()
				if !ok {
					http.NotFound(w, r)
					return
				}
				store.cancelCh <- id
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true, "approval": snapshot})
				return
			}
			if r.Method != http.MethodGet {
				w.WriteHeader(http.StatusMethodNotAllowed)
				return
			}
			id, err := strconv.ParseInt(rest, 10, 64)
			if err != nil {
				http.NotFound(w, r)
				return
			}
			store.mu.Lock()
			approval, ok := store.approvals[id]
			snapshot := copyACPApprovalTestMap(approval)
			store.mu.Unlock()
			if !ok {
				http.NotFound(w, r)
				return
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"ok": true, "approval": snapshot})
		default:
			http.NotFound(w, r)
		}
	}))
	return srv, store
}

func (s *acpApprovalTestHub) decide(id int64, status, selectedOption string) {
	s.mu.Lock()
	if approval := s.approvals[id]; approval != nil {
		approval["status"] = status
		approval["selected_option"] = selectedOption
	}
	s.mu.Unlock()
}

func (s *acpApprovalTestHub) firstRequest() map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.requests) == 0 {
		return nil
	}
	return copyACPApprovalTestMap(s.requests[0])
}

func (s *acpApprovalTestHub) cancelCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.cancelPeerHeaders)
}

func (s *acpApprovalTestHub) firstCancelPeerHeader() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.cancelPeerHeaders) == 0 {
		return ""
	}
	return s.cancelPeerHeaders[0]
}

func (s *acpApprovalTestHub) status(id int64) string {
	s.mu.Lock()
	defer s.mu.Unlock()
	if approval := s.approvals[id]; approval != nil {
		if status, ok := approval["status"].(string); ok {
			return status
		}
	}
	return ""
}

func newACPPermissionRelayFixture(t *testing.T, approvalTimeout time.Duration) (*ACPAgent, *acpApprovalTestHub) {
	t.Helper()
	srv, store := newACPApprovalTestHub(t)
	t.Cleanup(srv.Close)

	hc := hub.New(config.Config{
		BrokerURL:  srv.URL,
		BrokerAuth: "Bearer test",
		Name:       "acp-relay",
		StateDir:   t.TempDir(),
	})
	if _, err := hc.Register(context.Background()); err != nil {
		t.Fatalf("hub register: %v", err)
	}

	ag := &ACPAgent{
		Hub:                  hc,
		Command:              os.Args[0],
		Args:                 []string{"-test.run=^TestACPHelperProcess$"},
		Cwd:                  t.TempDir(),
		Env:                  []string{envACPWantHelper + "=1", envACPHelperMode + "=permission_relay"},
		Alias:                "acp-relay",
		AutoApprove:          false,
		ApprovalRelay:        true,
		ApprovalTimeout:      approvalTimeout,
		Timeout:              5 * time.Second,
		State:                NewStateStore(t.TempDir()),
		approvalPollInterval: 5 * time.Millisecond,
	}
	t.Cleanup(func() { _ = ag.Close() })
	return ag, store
}

type acpPermissionRelayPromptResult struct {
	reply string
	err   error
}

func startACPPermissionRelayPrompt(ctx context.Context, ag *ACPAgent) <-chan acpPermissionRelayPromptResult {
	resultCh := make(chan acpPermissionRelayPromptResult, 1)
	go func() {
		reply, err := ag.Client().RunRoomPrompt(ctx, "room-relay", "run relayed tool", nil, nil)
		resultCh <- acpPermissionRelayPromptResult{reply: reply, err: err}
	}()
	return resultCh
}

func waitForCreatedACPApproval(t *testing.T, store *acpApprovalTestHub) int64 {
	t.Helper()
	select {
	case id := <-store.createdCh:
		return id
	case <-time.After(3 * time.Second):
		t.Fatal("timed out waiting for hub approval creation")
		return 0
	}
}

func waitForACPPermissionRelayPrompt(t *testing.T, resultCh <-chan acpPermissionRelayPromptResult) acpPermissionRelayPromptResult {
	t.Helper()
	select {
	case result := <-resultCh:
		if result.err != nil {
			t.Fatalf("RunRoomPrompt: %v", result.err)
		}
		return result
	case <-time.After(5 * time.Second):
		t.Fatal("timed out waiting for ACP permission relay prompt")
		return acpPermissionRelayPromptResult{}
	}
}

func assertACPPermissionRelayRequest(t *testing.T, store *acpApprovalTestHub) {
	t.Helper()
	req := store.firstRequest()
	if req == nil {
		t.Fatal("missing recorded hub approval request")
	}
	if req["title"] != "Relayed permission test" {
		t.Fatalf("approval title = %v", req["title"])
	}
	if req["source_room_id"] != "room-relay" {
		t.Fatalf("approval source_room_id = %v, want room-relay", req["source_room_id"])
	}
	if req["requester_id"] != "acp-relay-peer" {
		t.Fatalf("approval requester_id = %v, want acp-relay-peer", req["requester_id"])
	}
	options, ok := req["options"].([]any)
	if !ok || len(options) != 3 {
		t.Fatalf("approval options = %#v, want 3 options", req["options"])
	}
	wantOptions := []string{"Allow once", "Allow always", "Reject once"}
	for i, want := range wantOptions {
		if options[i] != want {
			t.Fatalf("approval option %d = %v, want %q (all options %#v)", i, options[i], want, options)
		}
	}
	if summary, _ := req["summary"].(string); !strings.Contains(summary, "mock_write_file") {
		t.Fatalf("approval summary missing tool title: %q", summary)
	}
}

// Case 1: initialize + session/new per-room isolation.
func TestACPInitializeAndPerRoomSessionIsolation(t *testing.T) {
	logPath := filepath.Join(t.TempDir(), "acp.jsonl")
	state := NewStateStore(t.TempDir())
	client := NewACPClient(newHelperACPConfig(t, "default", logPath, true, state, nil))
	defer func() { _ = client.Close() }()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	// Lazy spawn: no process before first use.
	if pid := client.ProcessPID(); pid != 0 {
		t.Fatalf("expected lazy spawn (PID 0 before use), got %d", pid)
	}

	sessA1, err := client.EnsureSession(ctx, "room-A")
	if err != nil {
		t.Fatalf("EnsureSession room-A: %v", err)
	}
	sessB, err := client.EnsureSession(ctx, "room-B")
	if err != nil {
		t.Fatalf("EnsureSession room-B: %v", err)
	}
	if sessA1 == "" || sessB == "" || sessA1 == sessB {
		t.Fatalf("expected distinct non-empty sessions for room-A and room-B, got %q and %q", sessA1, sessB)
	}

	// Second turn in Room A reuses Room A's session.
	var turn2Session string
	replyA, err := client.RunRoomPrompt(ctx, "room-A", "hello room A", func(sid string) {
		turn2Session = sid
	}, nil)
	if err != nil {
		t.Fatalf("RunRoomPrompt room-A: %v", err)
	}
	if turn2Session != sessA1 {
		t.Fatalf("expected room-A to reuse session %q, got %q", sessA1, turn2Session)
	}
	if !strings.Contains(replyA, "["+sessA1+"] hello room A") {
		t.Fatalf("unexpected room-A reply: %q", replyA)
	}

	// Verify StateStore persisted both room sessions.
	if got := state.Session("acp-test", "room-A")["session_id"]; got != sessA1 {
		t.Fatalf("persisted room-A session = %q, want %q", got, sessA1)
	}
	if got := state.Session("acp-test", "room-B")["session_id"]; got != sessB {
		t.Fatalf("persisted room-B session = %q, want %q", got, sessB)
	}

	// Verify initialize handshake and session/new count on the wire.
	entries := readMockACPLog(t, logPath)
	initCount := 0
	newCount := 0
	for _, e := range entries {
		switch e.Method {
		case "initialize":
			initCount++
			var p map[string]any
			if err := json.Unmarshal(e.Params, &p); err != nil {
				t.Fatalf("unmarshal initialize params: %v", err)
			}
			if v, _ := p["protocolVersion"].(float64); int(v) != 1 {
				t.Fatalf("protocolVersion = %v, want 1", p["protocolVersion"])
			}
			ci, _ := p["clientInfo"].(map[string]any)
			if ci["name"] != "peers-bridge" {
				t.Fatalf("clientInfo.name = %v, want peers-bridge", ci["name"])
			}
		case "session/new":
			newCount++
		}
	}
	if initCount != 1 {
		t.Fatalf("expected 1 initialize call, got %d", initCount)
	}
	if newCount != 2 {
		t.Fatalf("expected 2 session/new calls (room-A and room-B), got %d", newCount)
	}

	// ResetSession clears room-A so next call allocates a fresh session.
	client.ResetSession("room-A")
	sessA3, err := client.EnsureSession(ctx, "room-A")
	if err != nil {
		t.Fatalf("EnsureSession room-A after reset: %v", err)
	}
	if sessA3 == sessA1 {
		t.Fatalf("expected fresh session after reset, still got %q", sessA3)
	}

	if err := client.Close(); err != nil {
		t.Fatalf("Close: %v", err)
	}
	if pid := client.ProcessPID(); pid != 0 {
		t.Fatalf("expected PID 0 after Close, got %d", pid)
	}
}

// Case 2: session/prompt streaming updates (agent_message_chunk, tool_call,
// tool_call_update, agent_thought_chunk) + stray non-JSON stdout resilience +
// unknown server request -32601 + result text fallback.
func TestACPPromptStreamingUpdatesAndStrayStdoutResilience(t *testing.T) {
	var logMu sync.Mutex
	var logs []string
	logger := func(msg string) {
		logMu.Lock()
		logs = append(logs, msg)
		logMu.Unlock()
	}

	client := NewACPClient(newHelperACPConfig(t, "stray_and_updates", "", true, nil, logger))
	defer func() { _ = client.Close() }()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	var progMu sync.Mutex
	var stages []string
	var details []string
	reply, err := client.RunRoomPrompt(ctx, "room-stream", "inspect repo", nil, func(stage, detail string) {
		progMu.Lock()
		stages = append(stages, stage)
		details = append(details, detail)
		progMu.Unlock()
	})
	if err != nil {
		t.Fatalf("RunRoomPrompt: %v", err)
	}
	wantReply := "nested-part:flat-part:unk=-32601:inspect repo"
	if reply != wantReply {
		t.Fatalf("reply = %q, want %q", reply, wantReply)
	}

	progMu.Lock()
	gotStages := strings.Join(stages, ",")
	gotDetails := strings.Join(details, "|")
	progMu.Unlock()
	for _, wantStage := range []string{"agent_thought_chunk", "tool_call", "tool_call_update"} {
		if !strings.Contains(gotStages, wantStage) {
			t.Fatalf("missing progress stage %q in %q", wantStage, gotStages)
		}
	}
	if !strings.Contains(gotDetails, "read_file (running)") || !strings.Contains(gotDetails, "read_file (completed)") {
		t.Fatalf("unexpected progress details: %q", gotDetails)
	}

	// Verify stray stdout, invalid JSON, and stderr were logged safely.
	logMu.Lock()
	joinedLogs := strings.Join(logs, "\n")
	logMu.Unlock()
	for _, wantLog := range []string{"[acp stdout non-json]", "[acp stdout invalid json]", "[acp stderr]"} {
		if !strings.Contains(joinedLogs, wantLog) {
			t.Fatalf("expected logger to capture %q, got:\n%s", wantLog, joinedLogs)
		}
	}

	// Verify fallback text from JSON-RPC result when no agent_message_chunk arrives.
	fallbackReply, err := client.RunRoomPrompt(ctx, "room-stream", "FALLBACK_RESULT", nil, nil)
	if err != nil {
		t.Fatalf("fallback RunRoomPrompt: %v", err)
	}
	if !strings.HasPrefix(fallbackReply, "fallback-result-text:sess-") {
		t.Fatalf("unexpected fallback reply: %q", fallbackReply)
	}
}

// Case 3: session/request_permission for AutoApprove=true and AutoApprove=false.
func TestACPPermissionRequestAutoApproveAndReject(t *testing.T) {
	tests := []struct {
		name        string
		mode        string
		autoApprove bool
		want        string
	}{
		{
			name:        "auto_approve_true_selects_allow_once",
			mode:        "permission",
			autoApprove: true,
			want:        "perm:selected:opt_allow",
		},
		{
			name:        "auto_approve_false_selects_reject_once",
			mode:        "permission",
			autoApprove: false,
			want:        "perm:selected:opt_reject",
		},
		{
			name:        "auto_approve_false_no_reject_option_cancels",
			mode:        "permission_cancel_only",
			autoApprove: false,
			want:        "perm:cancelled:",
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			client := NewACPClient(newHelperACPConfig(t, tc.mode, "", tc.autoApprove, nil, nil))
			defer func() { _ = client.Close() }()

			ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
			defer cancel()

			got, err := client.RunRoomPrompt(ctx, "room-perm", "run tool", nil, nil)
			if err != nil {
				t.Fatalf("RunRoomPrompt: %v", err)
			}
			if got != tc.want {
				t.Fatalf("permission outcome reply = %q, want %q", got, tc.want)
			}
		})
	}
}

// Case 3b: opt-in hub approval relay for session/request_permission. The mock
// server interleaves an unknown request to prove the ACP stdio reader remains
// responsive while the human decision is pending.
func TestACPPermissionRelayApprovedRejectedAndTimeout(t *testing.T) {
	runDecidedScenario := func(t *testing.T, status, selectedOption, wantReply string) {
		t.Helper()
		ag, store := newACPPermissionRelayFixture(t, 2*time.Second)
		ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
		defer cancel()

		resultCh := startACPPermissionRelayPrompt(ctx, ag)
		approvalID := waitForCreatedACPApproval(t, store)
		assertACPPermissionRelayRequest(t, store)
		store.decide(approvalID, status, selectedOption)

		result := waitForACPPermissionRelayPrompt(t, resultCh)
		if result.reply != wantReply {
			t.Fatalf("permission relay reply = %q, want %q", result.reply, wantReply)
		}
		if got := store.cancelCount(); got != 0 {
			t.Fatalf("cancel call count after decided approval = %d, want 0", got)
		}
	}

	t.Run("approved_selected_option_maps_to_matching_acp_option", func(t *testing.T) {
		runDecidedScenario(t, "approved", "Allow always", "perm-relay:selected:opt_allow_always:unk=-32601")
	})

	t.Run("rejected_maps_to_reject_option", func(t *testing.T) {
		runDecidedScenario(t, "rejected", "", "perm-relay:selected:opt_reject:unk=-32601")
	})

	t.Run("timeout_fails_closed_and_cancels_hub_approval", func(t *testing.T) {
		ag, store := newACPPermissionRelayFixture(t, 150*time.Millisecond)
		ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
		defer cancel()

		resultCh := startACPPermissionRelayPrompt(ctx, ag)
		approvalID := waitForCreatedACPApproval(t, store)
		assertACPPermissionRelayRequest(t, store)

		result := waitForACPPermissionRelayPrompt(t, resultCh)
		want := "perm-relay:cancelled::unk=-32601"
		if result.reply != want {
			t.Fatalf("timeout permission relay reply = %q, want %q", result.reply, want)
		}
		if got := store.cancelCount(); got != 1 {
			t.Fatalf("cancel call count after timeout = %d, want 1", got)
		}
		if got := store.firstCancelPeerHeader(); got != "acp-relay-peer" {
			t.Fatalf("cancel X-Peers-Id = %q, want acp-relay-peer", got)
		}
		if got := store.status(approvalID); got != "cancelled" {
			t.Fatalf("hub approval status after timeout = %q, want cancelled", got)
		}
	})
}

// Case 4: Interrupt / context cancellation sends session/cancel cleanly.
func TestACPInterruptAndContextCancelSendsSessionCancel(t *testing.T) {
	t.Run("context_cancellation", func(t *testing.T) {
		logPath := filepath.Join(t.TempDir(), "cancel-ctx.jsonl")
		client := NewACPClient(newHelperACPConfig(t, "cancel_slow", logPath, true, nil, nil))
		defer func() { _ = client.Close() }()

		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		defer cancel()

		sid, err := client.EnsureSession(ctx, "room-cancel")
		if err != nil {
			t.Fatalf("EnsureSession: %v", err)
		}

		turnCtx, turnCancel := context.WithCancel(ctx)
		started := make(chan struct{}, 1)
		errCh := make(chan error, 1)
		go func() {
			_, pErr := client.Prompt(turnCtx, sid, "slow work", func(stage, detail string) {
				if stage == "tool_call" {
					select {
					case started <- struct{}{}:
					default:
					}
				}
			})
			errCh <- pErr
		}()

		select {
		case <-started:
		case <-time.After(5 * time.Second):
			t.Fatal("timed out waiting for slow prompt to start")
		}
		turnCancel()

		select {
		case pErr := <-errCh:
			if !errors.Is(pErr, context.Canceled) {
				t.Fatalf("expected context.Canceled, got %v", pErr)
			}
		case <-time.After(5 * time.Second):
			t.Fatal("timed out waiting for Prompt to return after cancel")
		}

		entry := waitForMockLogMethod(t, logPath, "session/cancel", 5*time.Second)
		var params map[string]any
		_ = json.Unmarshal(entry.Params, &params)
		if got := extractStringField(params, "sessionId"); got != sid {
			t.Fatalf("session/cancel sessionId = %q, want %q", got, sid)
		}
	})

	t.Run("agent_interrupt", func(t *testing.T) {
		logPath := filepath.Join(t.TempDir(), "cancel-agent.jsonl")
		var mu sync.Mutex
		var sentMsgs []map[string]any
		toolStarted := make(chan struct{}, 1)

		hubSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			switch r.URL.Path {
			case "/register":
				_ = json.NewEncoder(w).Encode(map[string]any{"id": "acp-peer-1"})
			case "/activity":
				var body map[string]any
				_ = json.NewDecoder(r.Body).Decode(&body)
				if detail, _ := body["activity_detail"].(string); strings.Contains(detail, "slow_tool") {
					select {
					case toolStarted <- struct{}{}:
					default:
					}
				}
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			case "/send-message":
				var body map[string]any
				_ = json.NewDecoder(r.Body).Decode(&body)
				mu.Lock()
				sentMsgs = append(sentMsgs, body)
				mu.Unlock()
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			}
		}))
		defer hubSrv.Close()

		hc := hub.New(config.Config{BrokerURL: hubSrv.URL, BrokerAuth: "Bearer test", Name: "acp-bot", StateDir: t.TempDir()})
		if _, err := hc.Register(context.Background()); err != nil {
			t.Fatalf("hub register: %v", err)
		}
		act := NewActivityStreamer(ActivityStreamerConfig{Sender: hc})
		ag := &ACPAgent{
			Hub:         hc,
			Command:     os.Args[0],
			Args:        []string{"-test.run=^TestACPHelperProcess$"},
			Cwd:         t.TempDir(),
			Env:         []string{envACPWantHelper + "=1", envACPHelperMode + "=cancel_slow", envACPHelperLog + "=" + logPath},
			Alias:       "acp-bot",
			AutoApprove: true,
			Timeout:     10 * time.Second,
			Activity:    act,
		}
		defer func() { _ = ag.Close() }()

		doneCh := make(chan error, 1)
		go func() {
			doneCh <- ag.HandleMessages(context.Background(), []hub.Message{
				{ID: 42, FromID: "human", RoomID: "direct:human", Text: "long task"},
			})
		}()

		select {
		case <-toolStarted:
		case <-time.After(5 * time.Second):
			t.Fatal("timed out waiting for slow_tool activity update")
		}
		ag.Interrupt("operator interrupt")

		select {
		case err := <-doneCh:
			if err != nil {
				t.Fatalf("HandleMessages after Interrupt returned error: %v", err)
			}
		case <-time.After(5 * time.Second):
			t.Fatal("timed out waiting for HandleMessages to finish after Interrupt")
		}

		waitForMockLogMethod(t, logPath, "session/cancel", 5*time.Second)

		mu.Lock()
		defer mu.Unlock()
		if len(sentMsgs) != 1 || sentMsgs[0]["text"] != "중단했습니다." {
			t.Fatalf("expected interrupt acknowledgement reply, got %+v", sentMsgs)
		}
	})
}

// Case 5: Subprocess crash recovery (kills mock server, next turn respawns +
// re-initializes + creates fresh session cleanly).
func TestACPSubprocessCrashRecovery(t *testing.T) {
	logPath := filepath.Join(t.TempDir(), "crash-recovery.jsonl")
	client := NewACPClient(newHelperACPConfig(t, "default", logPath, true, nil, nil))
	defer func() { _ = client.Close() }()

	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()

	var sess1 string
	reply1, err := client.RunRoomPrompt(ctx, "room-crash", "turn one", func(sid string) {
		sess1 = sid
	}, nil)
	if err != nil {
		t.Fatalf("turn 1: %v", err)
	}
	pid1 := client.ProcessPID()
	if pid1 <= 0 || sess1 == "" {
		t.Fatalf("expected live PID and session after turn 1, got pid=%d sess=%q", pid1, sess1)
	}
	if !strings.Contains(reply1, "["+sess1+"] turn one") {
		t.Fatalf("unexpected turn 1 reply: %q", reply1)
	}

	// Hard-kill the mock ACP subprocess.
	procHandle, err := os.FindProcess(pid1)
	if err != nil {
		t.Fatalf("FindProcess(%d): %v", pid1, err)
	}
	if err := procHandle.Kill(); err != nil {
		t.Fatalf("Kill(%d): %v", pid1, err)
	}

	// Next turn should respawn, re-initialize, create a fresh session, and succeed.
	var sess2 string
	reply2, err := client.RunRoomPrompt(ctx, "room-crash", "turn two", func(sid string) {
		sess2 = sid
	}, nil)
	if err != nil {
		t.Fatalf("turn 2 after crash: %v", err)
	}
	pid2 := client.ProcessPID()
	if pid2 <= 0 || pid2 == pid1 {
		t.Fatalf("expected new subprocess PID != %d, got %d", pid1, pid2)
	}
	if sess2 == "" || sess2 == sess1 {
		t.Fatalf("expected fresh session after crash recovery, got %q (prev %q)", sess2, sess1)
	}
	if !strings.Contains(reply2, "["+sess2+"] turn two") {
		t.Fatalf("unexpected turn 2 reply: %q", reply2)
	}

	entries := readMockACPLog(t, logPath)
	initPIDs := map[int]bool{}
	newPIDs := map[int]bool{}
	for _, e := range entries {
		if e.Method == "initialize" {
			initPIDs[e.PID] = true
		}
		if e.Method == "session/new" {
			newPIDs[e.PID] = true
		}
	}
	if !initPIDs[pid1] || !initPIDs[pid2] {
		t.Fatalf("expected initialize on both PIDs (%d, %d), saw %v", pid1, pid2, initPIDs)
	}
	if !newPIDs[pid1] || !newPIDs[pid2] {
		t.Fatalf("expected session/new on both PIDs (%d, %d), saw %v", pid1, pid2, newPIDs)
	}
}

// Case 6: Integration with WrapHandlerWithCommonCore (sync & async reception) +
// room-preserving reply routing.
func TestACPCommonCoreMiddlewareSyncAndAsyncRoomRouting(t *testing.T) {
	runCase := func(t *testing.T, asyncEnabled bool) {
		t.Helper()
		var mu sync.Mutex
		var sent []map[string]any
		var activities []map[string]any

		hubSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			switch r.URL.Path {
			case "/register":
				_ = json.NewEncoder(w).Encode(map[string]any{"id": "acp-core-peer"})
			case "/activity":
				var body map[string]any
				_ = json.NewDecoder(r.Body).Decode(&body)
				mu.Lock()
				activities = append(activities, body)
				mu.Unlock()
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			case "/send-message":
				var body map[string]any
				_ = json.NewDecoder(r.Body).Decode(&body)
				mu.Lock()
				sent = append(sent, body)
				mu.Unlock()
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			default:
				_ = json.NewEncoder(w).Encode(map[string]any{"ok": true})
			}
		}))
		defer hubSrv.Close()

		hc := hub.New(config.Config{
			BrokerURL:  hubSrv.URL,
			BrokerAuth: "Bearer test",
			Name:       "acp-core",
			StateDir:   t.TempDir(),
		})
		if _, err := hc.Register(context.Background()); err != nil {
			t.Fatalf("register: %v", err)
		}

		act := NewActivityStreamer(ActivityStreamerConfig{Sender: hc})
		ag := &ACPAgent{
			Hub:         hc,
			Command:     os.Args[0],
			Args:        []string{"-test.run=^TestACPHelperProcess$"},
			Cwd:         t.TempDir(),
			Env:         []string{envACPWantHelper + "=1", envACPHelperMode + "=default"},
			Alias:       "acp-core",
			AutoApprove: true,
			Timeout:     10 * time.Second,
			State:       NewStateStore(t.TempDir()),
			Activity:    act,
		}
		defer func() { _ = ag.Close() }()

		wrapped := WrapHandlerWithCommonCore(ag, CoreMiddlewareConfig{
			Hub:              hc,
			Activity:         act,
			InjectRoomHeader: true,
			Async: AsyncReceptionConfig{
				Enabled: asyncEnabled,
			},
		})
		mw, ok := wrapped.(*CoreMiddleware)
		if !ok {
			t.Fatalf("expected *CoreMiddleware, got %T", wrapped)
		}

		ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		defer cancel()

		msgs := []hub.Message{
			{ID: 101, FromID: "alice", ToID: "acp-core-peer", RoomID: "direct:alice", Text: "alpha message"},
			{ID: 102, FromID: "bob", ToID: "acp-core-peer", RoomID: "grp:team-beta", Text: "beta message"},
		}
		if err := mw.HandleMessages(ctx, msgs); err != nil {
			t.Fatalf("HandleMessages: %v", err)
		}
		mw.Wait()

		mu.Lock()
		gotSent := append([]map[string]any(nil), sent...)
		gotAct := append([]map[string]any(nil), activities...)
		mu.Unlock()

		if len(gotSent) != 2 {
			t.Fatalf("expected 2 replies, got %d: %+v", len(gotSent), gotSent)
		}

		byRoom := map[string]map[string]any{}
		for _, m := range gotSent {
			roomID, _ := m["room_id"].(string)
			byRoom[roomID] = m
		}

		aliceReply := byRoom["direct:alice"]
		if aliceReply == nil {
			t.Fatalf("missing reply for direct:alice in %+v", gotSent)
		}
		if aliceReply["to_id"] != "alice" || int64(aliceReply["reply_to_id"].(float64)) != 101 {
			t.Fatalf("alice routing mismatch: %+v", aliceReply)
		}
		aliceText, _ := aliceReply["text"].(string)
		if !strings.Contains(aliceText, "alpha message") || !strings.Contains(aliceText, "[Room: direct:alice (1:1 DM)]") {
			t.Fatalf("alice reply missing prompt/room header: %q", aliceText)
		}
		if strings.Contains(aliceText, "beta message") {
			t.Fatalf("cross-room leak in direct:alice reply: %q", aliceText)
		}

		bobReply := byRoom["grp:team-beta"]
		if bobReply == nil {
			t.Fatalf("missing reply for grp:team-beta in %+v", gotSent)
		}
		if bobReply["to_id"] != "bob" || int64(bobReply["reply_to_id"].(float64)) != 102 {
			t.Fatalf("bob routing mismatch: %+v", bobReply)
		}
		bobText, _ := bobReply["text"].(string)
		if !strings.Contains(bobText, "beta message") || !strings.Contains(bobText, "[Room: grp:team-beta (Group Chat)]") {
			t.Fatalf("bob reply missing prompt/room header: %q", bobText)
		}
		if strings.Contains(bobText, "alpha message") {
			t.Fatalf("cross-room leak in grp:team-beta reply: %q", bobText)
		}
		if !asyncEnabled && !strings.Contains(bobText, "[ROOM SWITCH:") {
			t.Fatalf("expected [ROOM SWITCH:] notice in sync mode when switching rooms, got: %q", bobText)
		}

		// Verify sessions in the two replies are distinct.
		alicePrefix := strings.SplitN(aliceText, "]", 2)[0]
		bobPrefix := strings.SplitN(bobText, "]", 2)[0]
		if alicePrefix == bobPrefix {
			t.Fatalf("expected distinct ACP sessions per room, both got %q", alicePrefix)
		}

		// Verify ActivityStreamer transitioned through working and back to idle.
		sawWorking := false
		sawIdle := false
		for _, a := range gotAct {
			if a["activity"] == "working" {
				sawWorking = true
			}
			if a["activity"] == "idle" {
				sawIdle = true
			}
		}
		if !sawWorking || !sawIdle {
			t.Fatalf("expected working and idle activity events, got %+v", gotAct)
		}
	}

	t.Run("sync", func(t *testing.T) {
		runCase(t, false)
	})
	t.Run("async", func(t *testing.T) {
		runCase(t, true)
	})
}
