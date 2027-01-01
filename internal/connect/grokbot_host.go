package connect

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/textproto"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
	"github.com/insightflo/peers-bridge/internal/hub"
	"github.com/insightflo/peers-bridge/internal/version"
)

const (
	DefaultGrokBotHeartbeatSec    = 20 * time.Second
	DefaultGrokBotSafetyPollSec   = 15 * time.Second
	DefaultGrokBotFollowupPollSec = 2500 * time.Millisecond
	DefaultGrokBotAgentRefreshSec = 60 * time.Second
	DefaultGrokHumanRouteTTL      = 24 * time.Hour
	DefaultGrokTopicRouteFreshTTL = 10 * time.Minute
	DefaultGrokGroupFollowupTTL   = 10 * time.Minute

	maxGrokIdempotentPendingAttempts = 20
)

type GrokHumanRoute struct {
	ToID        string `json:"to_id"`
	RoomID      string `json:"room_id"`
	ReplyFromID string `json:"reply_from_id"`
	UpdatedAt   string `json:"updated_at"`
}

type GrokPendingDelivery struct {
	BotName        string      `json:"bot_name"`
	RowKey         string      `json:"row_key"`
	RowKeys        []string    `json:"row_keys,omitempty"`
	IdempotencyKey string      `json:"idempotency_key,omitempty"`
	FromID         string      `json:"from_id"`
	ToID           string      `json:"to_id"`
	RoomID         string      `json:"room_id,omitempty"`
	ReplyToID      int64       `json:"reply_to_id,omitempty"`
	Text           string      `json:"text"`
	Media          []GrokMedia `json:"media,omitempty"`
	AttachmentIDs  []string    `json:"attachment_ids,omitempty"`
	TurnMessageID  int64       `json:"turn_message_id,omitempty"`
	CreatedAt      string      `json:"created_at"`
	LastError      string      `json:"last_error,omitempty"`
	Attempts       int         `json:"attempts,omitempty"`
}

type GrokUnknownDelivery struct {
	BotName        string   `json:"bot_name"`
	RowKey         string   `json:"row_key"`
	RowKeys        []string `json:"row_keys,omitempty"`
	IdempotencyKey string   `json:"idempotency_key,omitempty"`
	FromID         string   `json:"from_id"`
	ToID           string   `json:"to_id"`
	RoomID         string   `json:"room_id,omitempty"`
	ReplyToID      int64    `json:"reply_to_id,omitempty"`
	TurnMessageID  int64    `json:"turn_message_id,omitempty"`
	RecordedAt     string   `json:"recorded_at"`
	LastError      string   `json:"last_error,omitempty"`
	Reason         string   `json:"reason,omitempty"`
}

type GrokBridgeState struct {
	Alias              string                                    `json:"alias"`
	PeerID             string                                    `json:"peer_id"`
	HubSendIdempotency bool                                      `json:"hub_send_idempotency,omitempty"`
	Agents             []hub.AgentSpec                           `json:"agents"`
	SeenMessageIDs     []int64                                   `json:"seen_message_ids"`
	HumanRoutes        map[string]GrokHumanRoute                 `json:"human_routes"`
	PeerOriginRoutes   map[string]map[string]GrokHumanRoute      `json:"peer_origin_routes"`
	DeliveredKeys      map[string][]string                       `json:"delivered_keys"`
	PendingDeliveries  map[string]map[string]GrokPendingDelivery `json:"pending_deliveries,omitempty"`
	UnknownDeliveries  map[string]map[string]GrokUnknownDelivery `json:"unknown_deliveries,omitempty"`
	UpdatedAt          string                                    `json:"updated_at"`
}

func sanitizeGrokKeyToken(raw string, maxLen int) string {
	var b strings.Builder
	for _, r := range strings.TrimSpace(raw) {
		if (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || r == '-' || r == '_' || r == '.' || r == ':' {
			b.WriteRune(r)
		} else {
			b.WriteByte('_')
		}
		if b.Len() >= maxLen {
			break
		}
	}
	if b.Len() == 0 {
		return "x"
	}
	return b.String()
}

func buildGrokIdempotencyKey(fromID, botName, rowKey string, seq uint64) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s\x00%s\x00%s\x00%d", fromID, botName, rowKey, seq)))
	digest := hex.EncodeToString(sum[:12])
	key := fmt.Sprintf("grok:%s:%s:%d:%s", sanitizeGrokKeyToken(fromID, 20), sanitizeGrokKeyToken(rowKey, 36), seq, digest)
	if len(key) > 128 {
		key = key[:128]
	}
	return key
}

func cleanGrokRowKeys(keys []string) []string {
	if len(keys) == 0 {
		return nil
	}
	out := make([]string, 0, len(keys))
	seen := map[string]bool{}
	for _, k := range keys {
		k = strings.TrimSpace(k)
		if k != "" && !seen[k] {
			seen[k] = true
			out = append(out, k)
		}
	}
	if len(out) == 0 {
		return nil
	}
	return out
}

func cloneGrokPendingDelivery(rec GrokPendingDelivery) GrokPendingDelivery {
	out := rec
	out.RowKeys = append([]string(nil), rec.RowKeys...)
	out.Media = append([]GrokMedia(nil), rec.Media...)
	out.AttachmentIDs = append([]string(nil), rec.AttachmentIDs...)
	return out
}

func cloneGrokUnknownDelivery(rec GrokUnknownDelivery) GrokUnknownDelivery {
	out := rec
	out.RowKeys = append([]string(nil), rec.RowKeys...)
	return out
}

func normalizeGrokBridgeState(st *GrokBridgeState, alias string) {
	if st.Alias == "" {
		st.Alias = alias
	}
	if st.Agents == nil {
		st.Agents = []hub.AgentSpec{}
	}
	if st.HumanRoutes == nil {
		st.HumanRoutes = map[string]GrokHumanRoute{}
	}
	if st.PeerOriginRoutes == nil {
		st.PeerOriginRoutes = map[string]map[string]GrokHumanRoute{}
	}
	for bot, byPeer := range st.PeerOriginRoutes {
		if byPeer == nil {
			delete(st.PeerOriginRoutes, bot)
			continue
		}
		clean := make(map[string]GrokHumanRoute, len(byPeer))
		for pid, route := range byPeer {
			pid = strings.TrimSpace(pid)
			if pid == "" || strings.TrimSpace(route.ToID) == "" {
				continue
			}
			clean[pid] = route
		}
		if len(clean) == 0 {
			delete(st.PeerOriginRoutes, bot)
			continue
		}
		st.PeerOriginRoutes[bot] = clean
	}
	if st.DeliveredKeys == nil {
		st.DeliveredKeys = map[string][]string{}
	}
	protected := map[string]map[string]bool{}
	markProtected := func(bot, key string, rowKeys []string) {
		if protected[bot] == nil {
			protected[bot] = map[string]bool{}
		}
		if key != "" {
			protected[bot][key] = true
		}
		for _, rk := range rowKeys {
			if rk != "" {
				protected[bot][rk] = true
			}
		}
	}
	cleanPending := map[string]map[string]GrokPendingDelivery{}
	for bot, byKey := range st.PendingDeliveries {
		botKey := normalizeGrokLabel(bot)
		if botKey == "" || len(byKey) == 0 {
			continue
		}
		entries := make([]GrokPendingDelivery, 0, len(byKey))
		for mapKey, rec := range byKey {
			rowKey := strings.TrimSpace(rec.RowKey)
			if rowKey == "" {
				rowKey = strings.TrimSpace(mapKey)
			}
			rec.BotName = botKey
			rec.RowKey = rowKey
			rec.IdempotencyKey = strings.TrimSpace(rec.IdempotencyKey)
			rec.FromID = strings.TrimSpace(rec.FromID)
			rec.ToID = strings.TrimSpace(rec.ToID)
			rec.RoomID = strings.TrimSpace(rec.RoomID)
			rec.Text = strings.TrimSpace(rec.Text)
			rec.RowKeys = cleanGrokRowKeys(rec.RowKeys)
			rec.AttachmentIDs = cleanGrokRowKeys(rec.AttachmentIDs)
			rec.Media = append([]GrokMedia(nil), rec.Media...)
			if rowKey == "" || rec.FromID == "" || rec.ToID == "" || (rec.Text == "" && len(rec.Media) == 0 && len(rec.AttachmentIDs) == 0) {
				continue
			}
			if rec.IdempotencyKey == "" {
				rec.IdempotencyKey = buildGrokIdempotencyKey(rec.FromID, botKey, rowKey, 0)
			}
			entries = append(entries, rec)
		}
		if len(entries) == 0 {
			continue
		}
		sort.Slice(entries, func(i, j int) bool {
			if entries[i].CreatedAt != entries[j].CreatedAt {
				return entries[i].CreatedAt < entries[j].CreatedAt
			}
			return entries[i].RowKey < entries[j].RowKey
		})
		if len(entries) > 200 {
			entries = entries[len(entries)-200:]
		}
		inner := make(map[string]GrokPendingDelivery, len(entries))
		for _, rec := range entries {
			inner[rec.RowKey] = rec
			markProtected(botKey, rec.RowKey, rec.RowKeys)
		}
		cleanPending[botKey] = inner
	}
	st.PendingDeliveries = cleanPending

	cleanUnknown := map[string]map[string]GrokUnknownDelivery{}
	for bot, byKey := range st.UnknownDeliveries {
		botKey := normalizeGrokLabel(bot)
		if botKey == "" || len(byKey) == 0 {
			continue
		}
		entries := make([]GrokUnknownDelivery, 0, len(byKey))
		for mapKey, rec := range byKey {
			rowKey := strings.TrimSpace(rec.RowKey)
			if rowKey == "" {
				rowKey = strings.TrimSpace(mapKey)
			}
			rec.BotName = botKey
			rec.RowKey = rowKey
			rec.IdempotencyKey = strings.TrimSpace(rec.IdempotencyKey)
			rec.FromID = strings.TrimSpace(rec.FromID)
			rec.ToID = strings.TrimSpace(rec.ToID)
			rec.RoomID = strings.TrimSpace(rec.RoomID)
			rec.Reason = strings.TrimSpace(rec.Reason)
			rec.RowKeys = cleanGrokRowKeys(rec.RowKeys)
			if rowKey == "" {
				continue
			}
			entries = append(entries, rec)
		}
		if len(entries) == 0 {
			continue
		}
		sort.Slice(entries, func(i, j int) bool {
			if entries[i].RecordedAt != entries[j].RecordedAt {
				return entries[i].RecordedAt < entries[j].RecordedAt
			}
			return entries[i].RowKey < entries[j].RowKey
		})
		if len(entries) > 200 {
			entries = entries[len(entries)-200:]
		}
		inner := make(map[string]GrokUnknownDelivery, len(entries))
		for _, rec := range entries {
			inner[rec.RowKey] = rec
			markProtected(botKey, rec.RowKey, rec.RowKeys)
		}
		cleanUnknown[botKey] = inner
	}
	st.UnknownDeliveries = cleanUnknown

	seen := append([]int64(nil), st.SeenMessageIDs...)
	sort.Slice(seen, func(i, j int) bool { return seen[i] < seen[j] })
	if len(seen) > 500 {
		seen = seen[len(seen)-500:]
	}
	st.SeenMessageIDs = seen
	for bot, keys := range st.DeliveredKeys {
		botKey := normalizeGrokLabel(bot)
		prot := protected[botKey]
		clean := make([]string, 0, len(keys))
		existing := map[string]bool{}
		for _, key := range keys {
			key = strings.TrimSpace(key)
			if key != "" && !existing[key] && !prot[key] {
				existing[key] = true
				clean = append(clean, key)
			}
		}
		if len(clean) > 500 {
			clean = clean[len(clean)-500:]
		}
		st.DeliveredKeys[bot] = clean
	}
}

func loadGrokBridgeState(path, alias string) *GrokBridgeState {
	st := &GrokBridgeState{Alias: alias}
	b, err := os.ReadFile(path)
	if err == nil {
		_ = json.Unmarshal(b, st)
	}
	normalizeGrokBridgeState(st, alias)
	return st
}

func cloneGrokBridgeState(st GrokBridgeState) GrokBridgeState {
	out := st
	out.Agents = append([]hub.AgentSpec(nil), st.Agents...)
	out.SeenMessageIDs = append([]int64(nil), st.SeenMessageIDs...)
	out.HumanRoutes = make(map[string]GrokHumanRoute, len(st.HumanRoutes))
	for k, v := range st.HumanRoutes {
		out.HumanRoutes[k] = v
	}
	out.PeerOriginRoutes = make(map[string]map[string]GrokHumanRoute, len(st.PeerOriginRoutes))
	for bot, byPeer := range st.PeerOriginRoutes {
		if byPeer == nil {
			continue
		}
		inner := make(map[string]GrokHumanRoute, len(byPeer))
		for pid, route := range byPeer {
			inner[pid] = route
		}
		out.PeerOriginRoutes[bot] = inner
	}
	out.DeliveredKeys = make(map[string][]string, len(st.DeliveredKeys))
	for k, v := range st.DeliveredKeys {
		out.DeliveredKeys[k] = append([]string(nil), v...)
	}
	out.PendingDeliveries = make(map[string]map[string]GrokPendingDelivery, len(st.PendingDeliveries))
	for bot, byKey := range st.PendingDeliveries {
		if len(byKey) == 0 {
			continue
		}
		inner := make(map[string]GrokPendingDelivery, len(byKey))
		for k, rec := range byKey {
			inner[k] = cloneGrokPendingDelivery(rec)
		}
		out.PendingDeliveries[bot] = inner
	}
	out.UnknownDeliveries = make(map[string]map[string]GrokUnknownDelivery, len(st.UnknownDeliveries))
	for bot, byKey := range st.UnknownDeliveries {
		if len(byKey) == 0 {
			continue
		}
		inner := make(map[string]GrokUnknownDelivery, len(byKey))
		for k, rec := range byKey {
			inner[k] = cloneGrokUnknownDelivery(rec)
		}
		out.UnknownDeliveries[bot] = inner
	}
	return out
}

func writeGrokBridgeStateBytesAtomic(path string, data []byte) error {
	dir := filepath.Dir(path)
	if err := config.SecureDir(dir); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, filepath.Base(path)+".tmp.*")
	if err != nil {
		return err
	}
	tmpPath := tmp.Name()
	defer func() { _ = os.Remove(tmpPath) }()
	if err := tmp.Chmod(0600); err != nil {
		_ = tmp.Close()
		return err
	}
	if _, err := tmp.Write(data); err != nil {
		_ = tmp.Close()
		return err
	}
	if err := tmp.Close(); err != nil {
		return err
	}
	return os.Rename(tmpPath, path)
}

func saveGrokBridgeStateWithHook(path string, st GrokBridgeState, rev uint64, hook func(rev uint64, data []byte) error) error {
	normalizeGrokBridgeState(&st, st.Alias)
	st.UpdatedAt = time.Now().UTC().Format(time.RFC3339)
	b, err := json.MarshalIndent(st, "", "  ")
	if err != nil {
		return err
	}
	data := append(b, '\n')
	if hook != nil {
		if err := hook(rev, data); err != nil {
			return err
		}
	}
	return writeGrokBridgeStateBytesAtomic(path, data)
}

func saveGrokBridgeState(path string, st GrokBridgeState) error {
	return saveGrokBridgeStateWithHook(path, st, 0, nil)
}

func grokClientMeta() map[string]string {
	return map[string]string{
		"client_version": version.Version,
		"client_adapter": version.ClientAdapter(),
		"client_sha256":  version.ExecutableSHA256(),
	}
}

func mergeStringMap(dst map[string]any, src map[string]string) {
	for k, v := range src {
		if v != "" {
			dst[k] = v
		}
	}
}

type grokFollowupPending struct {
	Signature string
	ChangedAt time.Time
}

type DynamicGrokBotHost struct {
	Hub      *hub.Client
	Driver   GrokBotDriver
	Alias    string
	Logger   func(string)
	Activity *ActivityStreamer
	Async    AsyncReceptionConfig

	UpdateRequest           func()
	UpdateRequestWithClient func(*hub.Client)
	WakeCheckInterval       time.Duration
	WakeJumpThreshold       time.Duration
	OnWake                  func(jump time.Duration)

	nowFn            func() time.Time
	monoFn           func() time.Duration
	saveStateFn      func(path string, st GrokBridgeState) error
	saveWriteHook    func(rev uint64, data []byte) error
	sseMinBackoff    time.Duration
	sseMaxBackoff    time.Duration
	streamEventsFn   func(context.Context, string, func(hub.Event)) error
	followupInterval time.Duration
	followupStable   time.Duration

	deliverySeq atomic.Uint64

	// Lock ordering invariant: saveMu -> h.mu (NEVER acquire saveMu while holding h.mu).
	saveMu       sync.Mutex
	lastSavedRev uint64 // protected by saveMu

	mu               sync.RWMutex
	state            GrokBridgeState
	stateRev         uint64 // protected by mu; incremented on every mutation to state
	served           map[string]hub.ServedPeer
	lastHumanTurn    map[string]GrokHumanRoute
	roomTracker      *RoomContextTracker
	dispatcher       *AsyncDispatcher
	seededBots       map[string]bool
	activeTurns      map[string]int
	turnSeq          map[string]uint64
	claimedKeys      map[string]map[string]bool
	followupPending  map[string]grokFollowupPending
	followupBusy     map[string]string
	interruptSeqs    map[string]int64
	mediaCache       map[string]string
	mediaCacheOrder  []string
	lastAgentRefresh time.Time
	updateRunning    bool

	interruptEvent *GrokInterruptEvent
	wakeCh         chan struct{}
}

func NewDynamicGrokBotHost(hc *hub.Client, driver GrokBotDriver, alias string) *DynamicGrokBotHost {
	alias = strings.TrimSpace(alias)
	if alias == "" && hc != nil {
		alias = strings.TrimSpace(hc.Name)
	}
	if alias == "" {
		alias = "GrokBot"
	}
	stateDir := ""
	if hc != nil {
		stateDir = hc.StateDir
	}
	st := loadGrokBridgeState(filepath.Join(stateDir, "bridge-state.json"), alias)
	h := &DynamicGrokBotHost{
		Hub: hc, Driver: driver, Alias: alias, Logger: func(string) {},
		state: *st, served: map[string]hub.ServedPeer{}, lastHumanTurn: map[string]GrokHumanRoute{},
		roomTracker:     NewRoomContextTracker(),
		seededBots:      map[string]bool{},
		activeTurns:     map[string]int{},
		turnSeq:         map[string]uint64{},
		claimedKeys:     map[string]map[string]bool{},
		followupPending: map[string]grokFollowupPending{},
		followupBusy:    map[string]string{}, interruptSeqs: map[string]int64{},
		mediaCache: map[string]string{}, interruptEvent: NewGrokInterruptEvent(),
		wakeCh: make(chan struct{}, 1),
	}
	return h
}

func (h *DynamicGrokBotHost) now() time.Time {
	if h != nil && h.nowFn != nil {
		return h.nowFn().UTC()
	}
	return time.Now().UTC()
}

func (h *DynamicGrokBotHost) log(msg string) {
	if h != nil && h.Logger != nil {
		h.Logger(msg)
	}
}

func (h *DynamicGrokBotHost) statePath() string {
	if h == nil || h.Hub == nil {
		return "bridge-state.json"
	}
	return filepath.Join(h.Hub.StateDir, "bridge-state.json")
}

func (h *DynamicGrokBotHost) PeerID() string {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.state.PeerID
}

func (h *DynamicGrokBotHost) AgentsSnapshot() []hub.AgentSpec {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return append([]hub.AgentSpec(nil), h.state.Agents...)
}

func (h *DynamicGrokBotHost) ServedSnapshot() map[string]hub.ServedPeer {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make(map[string]hub.ServedPeer, len(h.served))
	for k, v := range h.served {
		out[k] = v
	}
	return out
}

func (h *DynamicGrokBotHost) saveState() error {
	// Strict lock order: saveMu -> h.mu (NEVER acquire saveMu while holding h.mu).
	// Holding saveMu across snapshot capture + atomic disk write guarantees that
	// concurrent callers serialize and no older snapshot can ever overwrite a
	// newer snapshot on disk.
	h.saveMu.Lock()
	defer h.saveMu.Unlock()

	h.mu.RLock()
	rev := h.stateRev
	st := cloneGrokBridgeState(h.state)
	fn := h.saveStateFn
	writeHook := h.saveWriteHook
	h.mu.RUnlock()

	if rev < h.lastSavedRev {
		return nil
	}

	path := h.statePath()
	var err error
	if fn != nil {
		err = fn(path, st)
	} else {
		err = saveGrokBridgeStateWithHook(path, st, rev, writeHook)
	}
	if err != nil {
		return err
	}
	if rev > h.lastSavedRev {
		h.lastSavedRev = rev
	}
	return nil
}

func (h *DynamicGrokBotHost) HubSupportsSendIdempotency() bool {
	h.mu.RLock()
	defer h.mu.RUnlock()
	return h.state.HubSendIdempotency
}

func (h *DynamicGrokBotHost) setHubSendIdempotency(supported bool) {
	h.mu.Lock()
	h.state.HubSendIdempotency = supported
	h.stateRev++
	h.mu.Unlock()
}

func (h *DynamicGrokBotHost) PendingDeliveriesSnapshot() map[string]map[string]GrokPendingDelivery {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make(map[string]map[string]GrokPendingDelivery, len(h.state.PendingDeliveries))
	for bot, byKey := range h.state.PendingDeliveries {
		if len(byKey) == 0 {
			continue
		}
		inner := make(map[string]GrokPendingDelivery, len(byKey))
		for k, rec := range byKey {
			inner[k] = cloneGrokPendingDelivery(rec)
		}
		out[bot] = inner
	}
	return out
}

func (h *DynamicGrokBotHost) UnknownDeliveriesSnapshot() map[string]map[string]GrokUnknownDelivery {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make(map[string]map[string]GrokUnknownDelivery, len(h.state.UnknownDeliveries))
	for bot, byKey := range h.state.UnknownDeliveries {
		if len(byKey) == 0 {
			continue
		}
		inner := make(map[string]GrokUnknownDelivery, len(byKey))
		for k, rec := range byKey {
			inner[k] = cloneGrokUnknownDelivery(rec)
		}
		out[bot] = inner
	}
	return out
}

func (h *DynamicGrokBotHost) UnknownDeliveryCount() int {
	h.mu.RLock()
	defer h.mu.RUnlock()
	total := 0
	for _, byKey := range h.state.UnknownDeliveries {
		total += len(byKey)
	}
	return total
}

func (h *DynamicGrokBotHost) updateServed(peers []hub.ServedPeer) {
	next := map[string]hub.ServedPeer{}
	for _, peer := range peers {
		peer.ID = strings.TrimSpace(peer.ID)
		peer.AgentID = strings.TrimSpace(peer.AgentID)
		peer.Alias = strings.TrimSpace(peer.Alias)
		if peer.ID != "" {
			next[peer.ID] = peer
		}
	}
	h.mu.Lock()
	h.served = next
	h.mu.Unlock()
}

func uniqueGrokAgentSpecs(in []hub.AgentSpec) []hub.AgentSpec {
	out := make([]hub.AgentSpec, 0, len(in))
	seenIDs := map[string]bool{}
	seenNames := map[string]bool{}
	for _, item := range in {
		item.ID = strings.TrimSpace(item.ID)
		item.Name = normalizeGrokLabel(item.Name)
		if item.Name == "" {
			continue
		}
		if item.ID == "" {
			item.ID = BotNameToAgentID(item.Name)
		}
		key := strings.ToLower(item.Name)
		if seenIDs[item.ID] || seenNames[key] {
			continue
		}
		seenIDs[item.ID] = true
		seenNames[key] = true
		out = append(out, item)
	}
	return out
}

func grokAgentIDForNameFromSpecs(name string, specs []hub.AgentSpec) string {
	for _, item := range specs {
		if strings.EqualFold(normalizeGrokLabel(item.Name), normalizeGrokLabel(name)) && strings.TrimSpace(item.ID) != "" {
			return strings.TrimSpace(item.ID)
		}
	}
	return ""
}

func sameGrokAgentSpecs(a, b []hub.AgentSpec) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i].ID != b[i].ID || a[i].Name != b[i].Name {
			return false
		}
	}
	return true
}

func resolveGrokAgentName(agentID string, specs []hub.AgentSpec) string {
	return normalizeGrokLabel(AgentIDToBotName(agentID, specs))
}

func (h *DynamicGrokBotHost) reconcileAgentSpecs(discovered []hub.AgentSpec, peers []hub.Peer, served []hub.ServedPeer) []hub.AgentSpec {
	h.mu.RLock()
	hostID := h.state.PeerID
	h.mu.RUnlock()
	return h.reconcileAgentSpecsForHost(discovered, peers, served, hostID)
}

func (h *DynamicGrokBotHost) reconcileAgentSpecsForHost(discovered []hub.AgentSpec, peers []hub.Peer, served []hub.ServedPeer, hostID string) []hub.AgentSpec {
	h.mu.RLock()
	saved := append([]hub.AgentSpec(nil), h.state.Agents...)
	h.mu.RUnlock()
	known := append(append([]hub.AgentSpec(nil), discovered...), saved...)
	type candidate struct {
		id     string
		legacy bool
	}
	candidates := map[string][]candidate{}
	addCandidate := func(agentID, peerHostID string) {
		agentID = strings.TrimSpace(agentID)
		if agentID == "" {
			return
		}
		if hostID != "" && peerHostID != "" && peerHostID != hostID {
			return
		}
		name := resolveGrokAgentName(agentID, known)
		if name == "" {
			return
		}
		key := strings.ToLower(name)
		cand := candidate{id: agentID, legacy: strings.HasPrefix(agentID, "grokbot:")}
		for _, existing := range candidates[key] {
			if existing.id == cand.id {
				return
			}
		}
		candidates[key] = append(candidates[key], cand)
	}
	for _, peer := range peers {
		addCandidate(peer.AgentID, peer.HostID)
	}
	for _, peer := range served {
		addCandidate(peer.AgentID, hostID)
	}
	out := make([]hub.AgentSpec, 0, len(discovered))
	for _, item := range discovered {
		name := normalizeGrokLabel(item.Name)
		if name == "" {
			continue
		}
		key := strings.ToLower(name)
		chosen := ""
		for _, cand := range candidates[key] {
			if cand.legacy {
				chosen = cand.id
				break
			}
		}
		if chosen == "" {
			for _, cand := range candidates[key] {
				chosen = cand.id
				break
			}
		}
		if chosen == "" {
			chosen = grokAgentIDForNameFromSpecs(name, saved)
		}
		if chosen == "" {
			chosen = strings.TrimSpace(item.ID)
		}
		if chosen == "" {
			chosen = BotNameToAgentID(name)
		}
		out = append(out, hub.AgentSpec{ID: chosen, Name: name})
	}
	return uniqueGrokAgentSpecs(out)
}

func (h *DynamicGrokBotHost) listMachinePeers(ctx context.Context) []hub.Peer {
	peers, err := h.Hub.ListPeers(ctx)
	if err != nil {
		return nil
	}
	return peers
}

func (h *DynamicGrokBotHost) refreshAgentsWithPeers(ctx context.Context, requireNonEmpty bool) error {
	fresh, err := h.Driver.ListBots(ctx)
	if err != nil {
		h.mu.Lock()
		h.lastAgentRefresh = time.Now()
		h.mu.Unlock()
		return err
	}
	if requireNonEmpty && len(fresh) == 0 {
		return nil
	}
	peers := h.listMachinePeers(ctx)
	servedMap := h.ServedSnapshot()
	served := make([]hub.ServedPeer, 0, len(servedMap))
	for _, peer := range servedMap {
		served = append(served, peer)
	}
	specs := h.reconcileAgentSpecs(fresh, peers, served)
	h.mu.Lock()
	changed := !sameGrokAgentSpecs(h.state.Agents, specs)
	h.state.Agents = specs
	if changed {
		h.stateRev++
	}
	h.lastAgentRefresh = time.Now()
	h.mu.Unlock()
	h.Hub.SetAgents(specs)
	if changed {
		_ = h.saveState()
	}
	return nil
}

func (h *DynamicGrokBotHost) RefreshAgents(ctx context.Context) error {
	return h.refreshAgentsWithPeers(ctx, false)
}

func (h *DynamicGrokBotHost) heartbeatWithID(ctx context.Context, id string) (*hub.HeartbeatResponse, error) {
	body := map[string]any{"id": id, "bridge_mode": "cloud", "agents": h.AgentsSnapshot()}
	mergeStringMap(body, grokClientMeta())
	var out struct {
		hub.HeartbeatResponse
		SendIdempotency bool `json:"send_idempotency"`
	}
	if err := h.Hub.JSON(ctx, "POST", "/heartbeat", body, &out); err != nil {
		return nil, err
	}
	if out.SendIdempotency {
		h.setHubSendIdempotency(true)
	}
	h.updateServed(out.ServedPeers)
	return &out.HeartbeatResponse, nil
}

func (h *DynamicGrokBotHost) prepareAgentsForAdoption(ctx context.Context, hostID string) {
	hostID = strings.TrimSpace(hostID)
	if hostID == "" {
		return
	}
	h.mu.RLock()
	current := append([]hub.AgentSpec(nil), h.state.Agents...)
	servedMap := make(map[string]hub.ServedPeer, len(h.served))
	for k, v := range h.served {
		servedMap[k] = v
	}
	h.mu.RUnlock()
	if len(current) == 0 {
		return
	}
	peers := h.listMachinePeers(ctx)
	served := make([]hub.ServedPeer, 0, len(servedMap))
	for _, peer := range servedMap {
		served = append(served, peer)
	}
	specs := h.reconcileAgentSpecsForHost(current, peers, served, hostID)
	h.mu.Lock()
	changed := !sameGrokAgentSpecs(h.state.Agents, specs)
	if changed {
		h.state.Agents = specs
		h.stateRev++
	}
	h.mu.Unlock()
	if changed {
		h.Hub.SetAgents(specs)
	}
}

func (h *DynamicGrokBotHost) adoptHost(ctx context.Context, id string) error {
	// Reconcile legacy child agent IDs before the very first adoption heartbeat.
	// Heartbeating unreconciled slug IDs can make the hub mint duplicate child
	// peers (notably orphaning the legacy grokbot:Grok Bot child 70gey445).
	h.prepareAgentsForAdoption(ctx, id)
	hb, err := h.heartbeatWithID(ctx, id)
	if err != nil {
		return err
	}
	if !hb.OK || hb.Reregister {
		return errors.New("heartbeat did not adopt existing GrokBot host")
	}
	h.mu.Lock()
	h.state.PeerID = id
	h.stateRev++
	h.mu.Unlock()
	if h.Hub != nil {
		_ = h.Hub.SavePeerID(id)
	}
	if err := h.reconcileCurrentAgents(ctx); err != nil {
		h.log("grokbot agent reconciliation warning: " + err.Error())
	}
	if err := h.saveState(); err != nil {
		return err
	}
	return nil
}

func (h *DynamicGrokBotHost) reconcileCurrentAgents(ctx context.Context) error {
	h.mu.RLock()
	current := append([]hub.AgentSpec(nil), h.state.Agents...)
	hostID := h.state.PeerID
	servedMap := make(map[string]hub.ServedPeer, len(h.served))
	for k, v := range h.served {
		servedMap[k] = v
	}
	h.mu.RUnlock()
	if len(current) == 0 {
		return nil
	}
	peers := h.listMachinePeers(ctx)
	if hostID != "" {
		filtered := peers[:0]
		for _, peer := range peers {
			if peer.HostID == "" || peer.HostID == hostID {
				filtered = append(filtered, peer)
			}
		}
		peers = filtered
	}
	served := make([]hub.ServedPeer, 0, len(servedMap))
	for _, peer := range servedMap {
		served = append(served, peer)
	}
	specs := h.reconcileAgentSpecs(current, peers, served)
	h.mu.Lock()
	changed := !sameGrokAgentSpecs(h.state.Agents, specs)
	if changed {
		h.state.Agents = specs
		h.stateRev++
	}
	h.mu.Unlock()
	if changed {
		h.Hub.SetAgents(specs)
		_, err := h.heartbeatWithID(ctx, hostID)
		return err
	}
	return nil
}

func (h *DynamicGrokBotHost) findExistingHostByAlias(ctx context.Context) string {
	peers, err := h.Hub.ListPeers(ctx)
	if err != nil {
		return ""
	}
	want := strings.ToLower(strings.TrimSpace(h.Alias))
	if want == "" {
		return ""
	}
	matches := []string{}
	seen := map[string]bool{}
	for _, peer := range peers {
		pid := strings.TrimSpace(peer.ID)
		if pid == "" || seen[pid] {
			continue
		}
		if !strings.EqualFold(strings.TrimSpace(peer.Kind), "openbot-host") {
			continue
		}
		alias := strings.ToLower(strings.TrimSpace(firstNonEmptyString(peer.Alias, peer.LogicalName, peer.DisplayName, peer.AgentName)))
		if alias != want {
			continue
		}
		seen[pid] = true
		matches = append(matches, pid)
	}
	if len(matches) == 0 {
		return ""
	}
	if len(matches) == 1 {
		return matches[0]
	}
	savedID := strings.TrimSpace(h.PeerID())
	if savedID != "" {
		for _, id := range matches {
			if id == savedID {
				return id
			}
		}
	}
	h.log(fmt.Sprintf("refusing ambiguous host adoption for alias %q: %d openbot-host peers match", h.Alias, len(matches)))
	return ""
}

func (h *DynamicGrokBotHost) Register(ctx context.Context) error {
	return h.register(ctx, true)
}

func (h *DynamicGrokBotHost) register(ctx context.Context, refreshAgents bool) error {
	if h.Hub == nil {
		return errors.New("hub client is required")
	}
	if h.Driver == nil {
		return errors.New("grokbot CDP driver is required")
	}
	if err := config.SecureDir(h.Hub.StateDir); err != nil {
		return err
	}
	if refreshAgents {
		if err := h.RefreshAgents(ctx); err != nil {
			h.log("grokbot CDP unavailable at startup; retaining saved bot roster and retrying lazily: " + err.Error())
		}
	}
	savedID := h.PeerID()
	if savedID != "" {
		if err := h.adoptHost(ctx, savedID); err == nil {
			return nil
		}
	}
	agents := h.AgentsSnapshot()
	payload := map[string]any{
		"logical_name": h.Alias,
		"kind":         "openbot-host",
		"role":         "grokbot",
		"bridge_mode":  "cloud",
		"agents":       agents,
		"pid":          0,
		"cwd":          h.Hub.StateDir,
		"summary":      fmt.Sprintf("Grok Bot synced terminal host (%d bots)", len(agents)),
	}
	if savedID != "" {
		payload["peer_id"] = savedID
	}
	mergeStringMap(payload, grokClientMeta())
	var res struct {
		ID              string           `json:"id"`
		ServedPeers     []hub.ServedPeer `json:"served_peers"`
		SendIdempotency bool             `json:"send_idempotency"`
	}
	err := h.Hub.JSON(ctx, "POST", "/register", payload, &res)
	if err != nil && hub.IsHTTPStatus(err, 409) {
		existingID := savedID
		if existingID == "" {
			existingID = h.findExistingHostByAlias(ctx)
		}
		if existingID == "" {
			return fmt.Errorf("register grokbot host: %w (refusing unsafe unregister-on-409 path)", err)
		}
		if adoptErr := h.adoptHost(ctx, existingID); adoptErr != nil {
			return fmt.Errorf("adopt existing grokbot host %q after 409: %w", existingID, adoptErr)
		}
		return nil
	}
	if err != nil {
		return fmt.Errorf("register grokbot host: %w", err)
	}
	res.ID = strings.TrimSpace(res.ID)
	if res.ID == "" {
		return errors.New("register grokbot host returned no peer id")
	}
	h.mu.Lock()
	h.state.PeerID = res.ID
	h.state.HubSendIdempotency = res.SendIdempotency
	h.stateRev++
	h.mu.Unlock()
	if n := h.UnknownDeliveryCount(); n > 0 {
		h.log(fmt.Sprintf("WARNING: %d unresolved unknown delivery record(s) present in bridge-state.json (operator inspection required)", n))
	}
	_ = h.Hub.SavePeerID(res.ID)
	h.updateServed(res.ServedPeers)
	if err := h.reconcileCurrentAgents(ctx); err != nil {
		h.log("grokbot agent reconciliation warning: " + err.Error())
	}
	return h.saveState()
}

func (h *DynamicGrokBotHost) reportActivity(peerID, state, detail string) {
	peerID = strings.TrimSpace(peerID)
	if peerID == "" {
		return
	}
	if len([]rune(detail)) > 120 {
		r := []rune(detail)
		detail = string(r[:120])
	}
	_ = h.Hub.JSON(context.Background(), "POST", "/activity", map[string]any{
		"id": peerID, "activity": state, "activity_detail": detail,
	}, nil)
}

func (h *DynamicGrokBotHost) recordDeliveredKeys(botName string, keys []string) {
	botName = normalizeGrokLabel(botName)
	if botName == "" || len(keys) == 0 {
		return
	}
	h.mu.Lock()
	h.recordDeliveredKeysLocked(botName, keys)
	h.mu.Unlock()
}

func parseGrokRouteTime(raw string) (time.Time, bool) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return time.Time{}, false
	}
	if ts, err := time.Parse(time.RFC3339Nano, raw); err == nil {
		return ts.UTC(), true
	}
	if ts, err := time.Parse(time.RFC3339, raw); err == nil {
		return ts.UTC(), true
	}
	return time.Time{}, false
}

func isGrokRouteWithinTTL(route GrokHumanRoute, now time.Time, ttl time.Duration) bool {
	if ttl <= 0 {
		return false
	}
	ts, ok := parseGrokRouteTime(route.UpdatedAt)
	if !ok {
		return false
	}
	return now.UTC().Sub(ts) <= ttl
}

func isASCIIWordRune(r rune) bool {
	return (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9') || r == '_'
}

func isPureASCII(s string) bool {
	for _, r := range s {
		if r > 127 {
			return false
		}
	}
	return true
}

func textContainsPeerToken(haystackLower, needle string) bool {
	needleLower := strings.ToLower(strings.TrimSpace(needle))
	if needleLower == "" || haystackLower == "" {
		return false
	}
	if !isPureASCII(needleLower) {
		return len([]rune(needleLower)) >= 2 && strings.Contains(haystackLower, needleLower)
	}
	if len(needleLower) < 3 {
		return false
	}
	start := 0
	for {
		idx := strings.Index(haystackLower[start:], needleLower)
		if idx < 0 {
			return false
		}
		abs := start + idx
		leftOK := true
		if abs > 0 {
			prev := []rune(haystackLower[:abs])
			if len(prev) > 0 && isASCIIWordRune(prev[len(prev)-1]) {
				leftOK = false
			}
		}
		rightOK := true
		end := abs + len(needleLower)
		if end < len(haystackLower) {
			next := []rune(haystackLower[end:])
			if len(next) > 0 && isASCIIWordRune(next[0]) {
				rightOK = false
			}
		}
		if leftOK && rightOK {
			return true
		}
		start = abs + 1
	}
}

func textMentionsPeer(haystackLower string, peer hub.Peer) bool {
	for _, candidate := range []string{peer.ID, peer.Alias, peer.LogicalName, peer.DisplayName, peer.AgentName} {
		if textContainsPeerToken(haystackLower, candidate) {
			return true
		}
	}
	return false
}

func (h *DynamicGrokBotHost) rememberHumanRoute(botName, toID, roomID, replyFromID string) {
	botName = normalizeGrokLabel(botName)
	toID = strings.TrimSpace(toID)
	roomID = strings.TrimSpace(roomID)
	replyFromID = strings.TrimSpace(replyFromID)
	if botName == "" || toID == "" {
		return
	}
	if roomID == "" {
		roomID = "direct:" + replyFromID
	}
	h.mu.Lock()
	if h.state.HumanRoutes == nil {
		h.state.HumanRoutes = map[string]GrokHumanRoute{}
	}
	h.state.HumanRoutes[botName] = GrokHumanRoute{
		ToID: toID, RoomID: roomID, ReplyFromID: replyFromID,
		UpdatedAt: h.now().Format(time.RFC3339),
	}
	h.stateRev++
	h.mu.Unlock()
}

func (h *DynamicGrokBotHost) recordHumanTurn(botName, toID, roomID, replyFromID string) GrokHumanRoute {
	botName = normalizeGrokLabel(botName)
	toID = strings.TrimSpace(toID)
	roomID = strings.TrimSpace(roomID)
	replyFromID = strings.TrimSpace(replyFromID)
	if botName == "" || toID == "" {
		return GrokHumanRoute{}
	}
	if roomID == "" {
		roomID = "direct:" + replyFromID
	}
	route := GrokHumanRoute{
		ToID: toID, RoomID: roomID, ReplyFromID: replyFromID,
		UpdatedAt: h.now().Format(time.RFC3339),
	}
	h.mu.Lock()
	if h.state.HumanRoutes == nil {
		h.state.HumanRoutes = map[string]GrokHumanRoute{}
	}
	if h.lastHumanTurn == nil {
		h.lastHumanTurn = map[string]GrokHumanRoute{}
	}
	h.state.HumanRoutes[botName] = route
	h.lastHumanTurn[botName] = route
	h.stateRev++
	h.mu.Unlock()
	return route
}

func (h *DynamicGrokBotHost) rememberPeerOriginRoute(botName, remotePeerID string, route GrokHumanRoute) {
	botName = normalizeGrokLabel(botName)
	remotePeerID = strings.TrimSpace(remotePeerID)
	route.ToID = strings.TrimSpace(route.ToID)
	route.RoomID = strings.TrimSpace(route.RoomID)
	route.ReplyFromID = strings.TrimSpace(route.ReplyFromID)
	if botName == "" || remotePeerID == "" || route.ToID == "" {
		return
	}
	if route.RoomID == "" && route.ReplyFromID != "" {
		route.RoomID = "direct:" + route.ReplyFromID
	}
	if strings.TrimSpace(route.UpdatedAt) == "" {
		route.UpdatedAt = h.now().Format(time.RFC3339)
	}
	h.mu.Lock()
	if h.state.PeerOriginRoutes == nil {
		h.state.PeerOriginRoutes = map[string]map[string]GrokHumanRoute{}
	}
	if h.state.PeerOriginRoutes[botName] == nil {
		h.state.PeerOriginRoutes[botName] = map[string]GrokHumanRoute{}
	}
	h.state.PeerOriginRoutes[botName][remotePeerID] = route
	h.stateRev++
	h.mu.Unlock()
}

func (h *DynamicGrokBotHost) recordPeerOriginForActiveTurn(ctx context.Context, botName, replyFromID string, route GrokHumanRoute, texts ...string) {
	if h.Hub == nil || strings.TrimSpace(route.ToID) == "" {
		return
	}
	joined := strings.ToLower(strings.TrimSpace(strings.Join(texts, "\n")))
	if joined == "" {
		return
	}
	peers := h.listMachinePeers(ctx)
	if len(peers) == 0 {
		return
	}
	hostID := strings.TrimSpace(h.PeerID())
	replyFromID = strings.TrimSpace(replyFromID)
	for _, peer := range peers {
		pid := strings.TrimSpace(peer.ID)
		if pid == "" || pid == replyFromID || pid == hostID {
			continue
		}
		if strings.EqualFold(strings.TrimSpace(peer.Role), "human") || strings.EqualFold(strings.TrimSpace(peer.Kind), "human") {
			continue
		}
		if textMentionsPeer(joined, peer) {
			h.rememberPeerOriginRoute(botName, pid, route)
		}
	}
}

func (h *DynamicGrokBotHost) resolveHumanRouteWithMeta(ctx context.Context, botName, replyFromID string) (string, string, GrokHumanRoute) {
	botName = normalizeGrokLabel(botName)
	now := h.now()
	h.mu.RLock()
	saved, ok := h.state.HumanRoutes[botName]
	h.mu.RUnlock()
	if ok && strings.TrimSpace(saved.ToID) != "" && isGrokRouteWithinTTL(saved, now, DefaultGrokHumanRouteTTL) {
		room := strings.TrimSpace(saved.RoomID)
		if room == "" {
			room = "direct:" + replyFromID
		}
		return strings.TrimSpace(saved.ToID), room, saved
	}
	if h.Hub != nil {
		peers, err := h.Hub.ListPeers(ctx)
		if err == nil {
			for _, peer := range peers {
				if strings.EqualFold(strings.TrimSpace(peer.Role), "human") && strings.TrimSpace(peer.ID) != "" {
					room := "direct:" + replyFromID
					h.rememberHumanRoute(botName, peer.ID, room, replyFromID)
					_ = h.saveState()
					return peer.ID, room, GrokHumanRoute{
						ToID:        peer.ID,
						RoomID:      room,
						ReplyFromID: replyFromID,
						UpdatedAt:   now.Format(time.RFC3339),
					}
				}
			}
		}
	}
	return "", "", GrokHumanRoute{}
}

func (h *DynamicGrokBotHost) resolveHumanRoute(ctx context.Context, botName, replyFromID string) (string, string) {
	toID, roomID, _ := h.resolveHumanRouteWithMeta(ctx, botName, replyFromID)
	return toID, roomID
}

func (h *DynamicGrokBotHost) resolveBotDMRoute(ctx context.Context, botName, remotePeerID, replyFromID string) (string, string) {
	botKey := normalizeGrokLabel(botName)
	remotePeerID = strings.TrimSpace(remotePeerID)
	now := h.now()
	if botKey != "" && remotePeerID != "" {
		h.mu.RLock()
		var origin GrokHumanRoute
		var ok bool
		if byPeer := h.state.PeerOriginRoutes[botKey]; byPeer != nil {
			origin, ok = byPeer[remotePeerID]
		}
		h.mu.RUnlock()
		if ok && strings.TrimSpace(origin.ToID) != "" && isGrokRouteWithinTTL(origin, now, DefaultGrokHumanRouteTTL) {
			room := strings.TrimSpace(origin.RoomID)
			if room == "" {
				room = "direct:" + replyFromID
			}
			return strings.TrimSpace(origin.ToID), room
		}
	}
	humanTo, humanRoom, route := h.resolveHumanRouteWithMeta(ctx, botName, replyFromID)
	if humanTo != "" {
		if strings.HasPrefix(humanRoom, "grp:") {
			// Never leak unrelated peer:* bot-to-bot DMs into grp:* rooms.
			return humanTo, "direct:" + replyFromID
		}
		if strings.HasPrefix(humanRoom, "task:") {
			if !isGrokRouteWithinTTL(route, now, DefaultGrokTopicRouteFreshTTL) {
				return humanTo, "direct:" + replyFromID
			}
			return humanTo, humanRoom
		}
		if humanRoom == "" {
			humanRoom = "direct:" + replyFromID
		}
		return humanTo, humanRoom
	}
	return "human", "direct:" + replyFromID
}

func (h *DynamicGrokBotHost) resolveFollowupRoute(ctx context.Context, botName, replyFromID string) (string, string) {
	toID, roomID, savedRoute := h.resolveHumanRouteWithMeta(ctx, botName, replyFromID)
	if toID == "" {
		return "", ""
	}
	if strings.HasPrefix(roomID, "grp:") {
		botKey := normalizeGrokLabel(botName)
		now := h.now()
		h.mu.RLock()
		lastTurn, hasLastTurn := h.lastHumanTurn[botKey]
		h.mu.RUnlock()
		allowGroup := isGrokRouteWithinTTL(savedRoute, now, DefaultGrokGroupFollowupTTL)
		if allowGroup && hasLastTurn {
			allowGroup = strings.TrimSpace(lastTurn.RoomID) == roomID && isGrokRouteWithinTTL(lastTurn, now, DefaultGrokGroupFollowupTTL)
		}
		if !allowGroup {
			roomID = "direct:" + replyFromID
		}
	}
	return toID, roomID
}

func (h *DynamicGrokBotHost) resolvePeerForBot(botName string) string {
	target := strings.ToLower(normalizeGrokLabel(botName))
	if target == "" {
		target = "grok bot"
	}
	agents := h.AgentsSnapshot()
	served := h.ServedSnapshot()
	pids := make([]string, 0, len(served))
	for pid := range served {
		pids = append(pids, pid)
	}
	sort.Strings(pids)
	for _, pid := range pids {
		info := served[pid]
		resolved := strings.ToLower(resolveGrokAgentName(firstNonEmptyString(info.AgentID, info.Alias), agents))
		if resolved == target || strings.ToLower(normalizeGrokLabel(info.Alias)) == target {
			return pid
		}
	}
	if len(served) == 1 {
		return pids[0]
	}
	return ""
}

func (h *DynamicGrokBotHost) resolveTargetBot(ctx context.Context, toID string) (string, string, error) {
	toID = strings.TrimSpace(toID)
	hostID := strings.TrimSpace(h.PeerID())
	lookupServed := func(id string) (string, string, bool) {
		served := h.ServedSnapshot()
		info, ok := served[id]
		if !ok {
			return "", "", false
		}
		agents := h.AgentsSnapshot()
		name := resolveGrokAgentName(firstNonEmptyString(info.AgentID, info.Alias, "Grok Bot"), agents)
		if name == "" {
			name = "Grok Bot"
		}
		return id, name, true
	}
	singleServed := func() (string, string, bool) {
		served := h.ServedSnapshot()
		if len(served) != 1 {
			return "", "", false
		}
		agents := h.AgentsSnapshot()
		for pid, info := range served {
			name := resolveGrokAgentName(firstNonEmptyString(info.AgentID, info.Alias, "Grok Bot"), agents)
			if name == "" {
				name = "Grok Bot"
			}
			return pid, name, true
		}
		return "", "", false
	}

	if toID != "" && toID != hostID {
		if pid, name, ok := lookupServed(toID); ok {
			return pid, name, nil
		}
		if hostID != "" {
			if _, err := h.heartbeatWithID(ctx, hostID); err == nil {
				if pid, name, ok := lookupServed(toID); ok {
					return pid, name, nil
				}
			}
		}
		return "", "", fmt.Errorf("target peer %q is not served by grokbot host %q", toID, hostID)
	}

	if pid, name, ok := singleServed(); ok {
		return pid, name, nil
	}
	if len(h.ServedSnapshot()) == 0 && hostID != "" {
		if _, err := h.heartbeatWithID(ctx, hostID); err == nil {
			if pid, name, ok := singleServed(); ok {
				return pid, name, nil
			}
		}
	}
	servedCount := len(h.ServedSnapshot())
	if servedCount > 1 {
		return "", "", fmt.Errorf("host-addressed target %q is ambiguous across %d served grokbot peers", firstNonEmptyString(toID, hostID), servedCount)
	}
	return "", "", fmt.Errorf("no served grokbot peer available for target %q on host %q", firstNonEmptyString(toID, hostID), hostID)
}

func grokCoalescedMessageIDs(m hub.Message) []int64 {
	ids := append([]int64(nil), m.CoalescedIDs...)
	if len(ids) == 0 && m.ID != 0 {
		ids = []int64{m.ID}
	}
	return ids
}

func coalesceGrokBotMessages(messages []hub.Message, defaultToID string) []hub.Message {
	normalized := make([]hub.Message, 0, len(messages))
	for _, m := range messages {
		if strings.TrimSpace(m.ToID) == "" {
			m.ToID = defaultToID
		}
		normalized = append(normalized, m)
	}
	return hub.CoalesceMessages(normalized)
}

func FormatGrokPrompt(m hub.Message, localFiles []string, downloadErr string) string {
	lines := []string{}
	fromID := strings.TrimSpace(m.FromID)
	fromRole := strings.ToLower(strings.TrimSpace(m.FromRole))
	fromDisplay := strings.TrimSpace(m.FromAlias)
	if fromDisplay == "" {
		fromDisplay = fromID
	}
	fromHost := strings.TrimSpace(m.FromHostAlias)
	roomID := strings.TrimSpace(m.RoomID)
	isHuman := fromRole == "human" || fromID == "dashboard" || IsHumanSender(m)
	if !isHuman && fromID != "" && (fromRole != "" || roomID == "" || strings.HasPrefix(roomID, "peer:")) {
		hostPart := ""
		if fromHost != "" && !strings.EqualFold(fromHost, fromDisplay) {
			hostPart = " · " + fromHost
		}
		lines = append(lines, fmt.Sprintf("[발신: %s%s (ID: %s)]", fromDisplay, hostPart, fromID))
		if roomID == "" || strings.HasPrefix(roomID, "peer:") {
			lines = append(lines, "(이 대화창의 답장은 사용자(대시보드)에게 전달됩니다. 발신 봇에게 회신이 필요하면 peers 스킬로 직접 보내세요.)")
		}
	}
	if reply := strings.TrimSpace(m.ReplyToText); reply != "" {
		who := strings.TrimSpace(m.ReplyToAlias)
		if who == "" {
			who = "이전 메시지"
		}
		lines = append(lines, "> ["+who+"] "+reply)
	}
	if body := strings.TrimSpace(m.Text); body != "" {
		lines = append(lines, body)
	}
	if len(m.Attachments) > 0 || len(localFiles) > 0 || downloadErr != "" {
		lines = append(lines, "[첨부파일]")
		for i, att := range m.Attachments {
			name := att.Name
			if name == "" {
				name = fmt.Sprintf("file-%d", i)
			}
			mimeType := att.Mime
			if mimeType == "" {
				mimeType = "file"
			}
			if i < len(localFiles) && strings.TrimSpace(localFiles[i]) != "" {
				lines = append(lines, fmt.Sprintf("- %s (%s, %dB): %s", name, mimeType, att.Size, localFiles[i]))
				continue
			}
			if downloadErr != "" {
				lines = append(lines, fmt.Sprintf("- %s (다운로드 실패: %s)", name, downloadErr))
			} else {
				lines = append(lines, fmt.Sprintf("- %s (%s, %dB)", name, mimeType, att.Size))
			}
		}
	}
	out := strings.TrimSpace(strings.Join(lines, "\n"))
	if out == "" {
		return "(empty)"
	}
	return out
}

func grokBotRoomKey(botName string) string {
	return strings.ToLower(normalizeGrokLabel(botName))
}

func (h *DynamicGrokBotHost) ensureRoomTracker() *RoomContextTracker {
	h.mu.RLock()
	tr := h.roomTracker
	h.mu.RUnlock()
	if tr != nil {
		return tr
	}
	h.mu.Lock()
	if h.roomTracker == nil {
		h.roomTracker = NewRoomContextTracker()
	}
	tr = h.roomTracker
	h.mu.Unlock()
	return tr
}

func (h *DynamicGrokBotHost) lastRoomForBot(botName string) string {
	botKey := grokBotRoomKey(botName)
	if botKey == "" {
		return ""
	}
	return h.ensureRoomTracker().LastRoom(botKey)
}

func (h *DynamicGrokBotHost) setLastRoomForBot(botName, roomID string) {
	botKey := grokBotRoomKey(botName)
	if botKey == "" {
		return
	}
	h.ensureRoomTracker().Commit(botKey, roomID)
}

func FormatGrokPromptWithRoomContext(m hub.Message, localFiles []string, downloadErr, currRoomID, prevRoomID string) string {
	base := FormatGrokPrompt(m, localFiles, downloadErr)
	currRoomID = strings.TrimSpace(currRoomID)
	prevRoomID = strings.TrimSpace(prevRoomID)
	if currRoomID == "" {
		return base
	}
	prefix := []string{}
	if notice := formatRoomSwitchNotice(prevRoomID, currRoomID, false); notice != "" {
		prefix = append(prefix, notice)
	}
	roomHeader := "[Room: " + currRoomID + "]"
	if kind := classifyRoomKind(currRoomID); kind != "" {
		roomHeader += " (" + kind + ")"
	}
	prefix = append(prefix, roomHeader)
	return strings.Join(prefix, "\n") + "\n" + base
}

func (h *DynamicGrokBotHost) uploadAttachmentBytes(ctx context.Context, data []byte, filename, mimeType, fromID string) (string, error) {
	if len(data) == 0 {
		return "", errors.New("empty media data")
	}
	filename = strings.TrimSpace(filename)
	if filename == "" {
		filename = "media.bin"
	}
	filename = strings.NewReplacer("\r", "_", "\n", "_", "\"", "_", "/", "_", "\\", "_").Replace(filename)
	if mimeType == "" {
		mimeType = "application/octet-stream"
	}
	var buf bytes.Buffer
	mw := multipart.NewWriter(&buf)
	if strings.TrimSpace(fromID) != "" {
		if err := mw.WriteField("from_id", fromID); err != nil {
			return "", err
		}
	}
	header := make(textproto.MIMEHeader)
	header.Set("Content-Disposition", fmt.Sprintf(`form-data; name="file"; filename="%s"`, filename))
	header.Set("Content-Type", mimeType)
	fw, err := mw.CreatePart(header)
	if err != nil {
		return "", err
	}
	if _, err := fw.Write(data); err != nil {
		return "", err
	}
	if err := mw.Close(); err != nil {
		return "", err
	}
	base := strings.TrimRight(h.Hub.BaseURL, "/")
	req, err := http.NewRequestWithContext(ctx, "POST", base+"/attachments", &buf)
	if err != nil {
		return "", err
	}
	req.Header.Set("User-Agent", "peers-go/"+version.Version)
	req.Header.Set("Content-Type", mw.FormDataContentType())
	if auth := config.NormalizeAuth(h.Hub.Auth); auth != "" {
		req.Header.Set("Authorization", auth)
	}
	hc := h.Hub.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := hc.Do(req)
	if err != nil {
		return "", err
	}
	b, readErr := io.ReadAll(resp.Body)
	resp.Body.Close()
	if readErr != nil {
		return "", readErr
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return "", &hub.HTTPError{StatusCode: resp.StatusCode, Status: resp.Status, Body: strings.TrimSpace(string(b))}
	}
	var out struct {
		ID           string `json:"id"`
		AttachmentID string `json:"attachment_id"`
	}
	if err := json.Unmarshal(b, &out); err != nil {
		return "", err
	}
	if out.ID != "" {
		return out.ID, nil
	}
	if out.AttachmentID != "" {
		return out.AttachmentID, nil
	}
	return "", errors.New("attachments upload response did not include id")
}

func (h *DynamicGrokBotHost) uploadRowMedia(ctx context.Context, fromPeerID string, media []GrokMedia) []string {
	if len(media) == 0 {
		return nil
	}
	out := []string{}
	for _, item := range media {
		if len(out) >= 5 {
			break
		}
		src := strings.TrimSpace(item.Src)
		if src == "" {
			continue
		}
		h.mu.RLock()
		cached := h.mediaCache[src]
		h.mu.RUnlock()
		if cached != "" {
			out = append(out, cached)
			continue
		}
		data, filename, mimeType, err := h.Driver.FetchMediaBytes(ctx, src, firstNonEmptyString(item.Kind, "image"))
		if err != nil || len(data) == 0 {
			if err != nil {
				h.log("outbound media fetch failed: " + err.Error())
			}
			continue
		}
		aid, err := h.uploadAttachmentBytes(ctx, data, filename, mimeType, fromPeerID)
		if err != nil || aid == "" {
			if err != nil {
				h.log("outbound media upload failed: " + err.Error())
			}
			continue
		}
		h.mu.Lock()
		h.mediaCache[src] = aid
		h.mediaCacheOrder = append(h.mediaCacheOrder, src)
		for len(h.mediaCacheOrder) > 200 {
			old := h.mediaCacheOrder[0]
			h.mediaCacheOrder = h.mediaCacheOrder[1:]
			delete(h.mediaCache, old)
		}
		h.mu.Unlock()
		out = append(out, aid)
	}
	return out
}

type grokSendOutcome int

const (
	grokSendOutcomeDelivered grokSendOutcome = iota
	grokSendOutcomeDefiniteFailure
	grokSendOutcomeAmbiguous
	grokSendOutcomeConflict
)

type grokSendResult struct {
	Outcome            grokSendOutcome
	Duplicate          bool
	IdempotencyApplied bool
	MessageID          int64
	ErrorCode          string
	Err                error
}

func isGrokPreSendNetworkError(err error) bool {
	if err == nil {
		return false
	}
	var dnsErr *net.DNSError
	if errors.As(err, &dnsErr) {
		return true
	}
	var opErr *net.OpError
	if errors.As(err, &opErr) && opErr.Op == "dial" {
		return true
	}
	return false
}

func isGrokTimeoutError(err error) bool {
	if err == nil {
		return false
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return true
	}
	var netErr net.Error
	return errors.As(err, &netErr) && netErr.Timeout()
}

// sendGrokMessageTracked executes a single non-retried POST /send-message
// (with an optional stable idempotency_key) and classifies failures into
// definite pre-commit rejections, 409 idempotency conflicts, vs ambiguous
// post-write outcomes where the hub may already have committed the message.
func (h *DynamicGrokBotHost) sendGrokMessageTracked(ctx context.Context, fromID, toID, text, roomID string, replyToID int64, attachmentIDs []string, idempotencyKey string) grokSendResult {
	if h == nil || h.Hub == nil {
		return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, Err: errors.New("hub client is required")}
	}
	if err := ctx.Err(); err != nil {
		return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, Err: err}
	}
	body := map[string]any{"from_id": fromID, "to_id": toID, "text": text}
	if roomID != "" {
		body["room_id"] = roomID
	}
	if replyToID != 0 {
		body["reply_to_id"] = replyToID
	}
	if len(attachmentIDs) > 0 {
		body["attachments"] = attachmentIDs
	}
	idempotencyKey = strings.TrimSpace(idempotencyKey)
	if idempotencyKey != "" {
		body["idempotency_key"] = idempotencyKey
	}
	payload, err := json.Marshal(body)
	if err != nil {
		return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, Err: err}
	}
	var wroteRequest atomic.Bool
	var gotFirstByte atomic.Bool
	trace := &httptrace.ClientTrace{
		WroteRequest: func(info httptrace.WroteRequestInfo) {
			if info.Err == nil {
				wroteRequest.Store(true)
			}
		},
		GotFirstResponseByte: func() {
			gotFirstByte.Store(true)
		},
	}
	reqCtx := httptrace.WithClientTrace(ctx, trace)
	base := strings.TrimRight(h.Hub.BaseURL, "/")
	req, err := http.NewRequestWithContext(reqCtx, "POST", base+"/send-message", bytes.NewReader(payload))
	if err != nil {
		return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, Err: err}
	}
	req.Header.Set("User-Agent", "peers-go/"+version.Version)
	req.Header.Set("Content-Type", "application/json")
	if auth := config.NormalizeAuth(h.Hub.Auth); auth != "" {
		req.Header.Set("Authorization", auth)
	}
	hc := h.Hub.HTTP
	if hc == nil {
		hc = http.DefaultClient
	}
	resp, err := hc.Do(req)
	if err != nil {
		if isGrokPreSendNetworkError(err) {
			return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, Err: err}
		}
		if wroteRequest.Load() || gotFirstByte.Load() || isGrokTimeoutError(err) {
			return grokSendResult{Outcome: grokSendOutcomeAmbiguous, Err: err}
		}
		return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, Err: err}
	}
	b, rerr := io.ReadAll(resp.Body)
	resp.Body.Close()
	if rerr != nil {
		return grokSendResult{Outcome: grokSendOutcomeAmbiguous, Err: rerr}
	}
	var parsed struct {
		OK                 *bool  `json:"ok"`
		Duplicate          bool   `json:"duplicate"`
		IdempotencyApplied bool   `json:"idempotency_applied"`
		MessageID          int64  `json:"message_id"`
		ID                 int64  `json:"id"`
		Error              string `json:"error"`
	}
	if len(b) > 0 {
		_ = json.Unmarshal(b, &parsed)
	}
	if resp.StatusCode >= 200 && resp.StatusCode < 300 {
		if parsed.OK != nil && !*parsed.OK {
			errMsg := strings.TrimSpace(parsed.Error)
			if errMsg == "" {
				errMsg = "send-message rejected"
			}
			return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, ErrorCode: parsed.Error, Err: errors.New(errMsg)}
		}
		if idempotencyKey != "" {
			h.setHubSendIdempotency(parsed.IdempotencyApplied)
		}
		msgID := parsed.MessageID
		if msgID == 0 {
			msgID = parsed.ID
		}
		return grokSendResult{
			Outcome:            grokSendOutcomeDelivered,
			Duplicate:          parsed.Duplicate,
			IdempotencyApplied: parsed.IdempotencyApplied,
			MessageID:          msgID,
		}
	}
	he := &hub.HTTPError{StatusCode: resp.StatusCode, Status: resp.Status, Body: strings.TrimSpace(string(b))}
	if resp.StatusCode == http.StatusConflict && idempotencyKey != "" {
		errCode := strings.TrimSpace(parsed.Error)
		if errCode == "" {
			errCode = "idempotency_key_conflict"
		}
		return grokSendResult{Outcome: grokSendOutcomeConflict, ErrorCode: errCode, Err: he}
	}
	if resp.StatusCode == http.StatusInternalServerError ||
		resp.StatusCode == http.StatusBadGateway ||
		resp.StatusCode == http.StatusGatewayTimeout {
		return grokSendResult{Outcome: grokSendOutcomeAmbiguous, ErrorCode: parsed.Error, Err: he}
	}
	return grokSendResult{Outcome: grokSendOutcomeDefiniteFailure, ErrorCode: parsed.Error, Err: he}
}

func (h *DynamicGrokBotHost) sendGrokMessage(ctx context.Context, fromID, toID, text, roomID string, replyToID int64, attachmentIDs []string) error {
	return h.sendGrokMessageTracked(ctx, fromID, toID, text, roomID, replyToID, attachmentIDs, "").Err
}

func isBotPeerDMMessage(m hub.Message) bool {
	return IsBotPeerDM(m)
}

func (h *DynamicGrokBotHost) processMessage(ctx context.Context, m hub.Message) {
	toID := strings.TrimSpace(m.ToID)
	if toID == "" {
		toID = h.PeerID()
	}
	fromID := strings.TrimSpace(m.FromID)
	roomID := strings.TrimSpace(m.RoomID)
	replyFromID, botName, resolveErr := h.resolveTargetBot(ctx, toID)
	if resolveErr != nil {
		h.log(fmt.Sprintf("ignoring message %d for unserved target %q: %v", m.ID, toID, resolveErr))
		return
	}
	if botName == "" {
		botName = "Grok Bot"
	}
	isHuman := IsHumanSender(m)
	var activeHumanRoute GrokHumanRoute
	if isHuman && fromID != "" {
		activeHumanRoute = h.recordHumanTurn(botName, fromID, roomID, replyFromID)
	}

	if hub.IsInterruptText(m.Text) {
		_ = h.Driver.SelectBot(ctx, botName)
		h.Driver.Interrupt(ctx)
		h.interruptEvent.Clear()
		h.reportActivity(replyFromID, "idle", "")
		_ = h.sendGrokMessage(ctx, replyFromID, fromID, fmt.Sprintf("⏹ [%s] 현재 작업을 중단했습니다.", botName), roomID, m.ID, nil)
		_ = h.saveState()
		return
	}
	if isHuman && fromID != "" {
		h.recordPeerOriginForActiveTurn(ctx, botName, replyFromID, activeHumanRoute, m.Text)
	}

	localFiles := []string{}
	downloadErr := ""
	if len(m.Attachments) > 0 {
		files, err := h.Hub.DownloadAttachments(ctx, m)
		localFiles = files
		if err != nil {
			downloadErr = err.Error()
			h.log("incoming attachment download failed: " + err.Error())
		}
	}
	currRoom := roomID
	if currRoom == "" && strings.TrimSpace(replyFromID) != "" {
		currRoom = "direct:" + strings.TrimSpace(replyFromID)
	}
	prevRoom := h.lastRoomForBot(botName)
	prompt := FormatGrokPromptWithRoomContext(m, localFiles, downloadErr, currRoom, prevRoom)

	botDM := isBotPeerDMMessage(m)
	if botDM && fromID != "" {
		raw := strings.TrimSpace(m.Text)
		if ShouldSuppressBotAlert(raw) || !AntiLoopAllow(BotAntiLoopKey(fromID, raw), 180*time.Second) {
			h.log(fmt.Sprintf("suppressed bot-to-bot alert/duplicate from %s to prevent loop", fromID))
			_ = h.saveState()
			return
		}
	}

	targetToID := fromID
	targetRoomID := roomID
	attachReplyTo := m.ID
	if botDM {
		targetToID, targetRoomID = h.resolveBotDMRoute(ctx, botName, fromID, replyFromID)
		attachReplyTo = 0
	}

	var bubbleMu sync.Mutex
	streamedCount := 0
	bubbleAttemptedCount := 0
	firstBubbleReplyUsed := false
	var streamedTexts []string
	var emitBubbleErr error
	turnDeliveredKeys := map[string]bool{}
	failedBubbleKeys := map[string]bool{}
	emitBubble := func(rowKey, text string, media []GrokMedia) {
		clean := strings.TrimSpace(text)
		rowKey = strings.TrimSpace(rowKey)
		if clean != "" {
			bubbleMu.Lock()
			streamedTexts = append(streamedTexts, clean)
			bubbleMu.Unlock()
		}
		if rowKey != "" {
			bubbleMu.Lock()
			alreadyInTurn := turnDeliveredKeys[rowKey] || failedBubbleKeys[rowKey]
			bubbleMu.Unlock()
			if alreadyInTurn || !h.tryClaimTurnRowKey(botName, rowKey) {
				return
			}
		}
		attIDs := h.uploadRowMedia(ctx, replyFromID, media)
		if clean == "" && len(attIDs) == 0 {
			if rowKey != "" {
				h.releaseRowKeyClaim(botName, rowKey)
			}
			return
		}
		bubbleMu.Lock()
		bubbleAttemptedCount++
		attemptIdx := bubbleAttemptedCount
		replyTo := int64(0)
		if !firstBubbleReplyUsed && attachReplyTo != 0 {
			replyTo = attachReplyTo
			firstBubbleReplyUsed = true
		}
		bubbleMu.Unlock()
		pendingKey := rowKey
		var rowKeys []string
		var claimed []string
		if rowKey != "" {
			rowKeys = []string{rowKey}
			claimed = []string{rowKey}
		} else {
			pendingKey = fmt.Sprintf("turn:%d:bubble:%d", m.ID, attemptIdx)
			if m.ID == 0 {
				pendingKey = fmt.Sprintf("turn:%d:bubble:%d", h.now().UnixNano(), attemptIdx)
			}
		}
		staged, stageErr := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
			BotName:       botName,
			RowKey:        pendingKey,
			RowKeys:       rowKeys,
			FromID:        replyFromID,
			ToID:          targetToID,
			RoomID:        targetRoomID,
			ReplyToID:     replyTo,
			Text:          clean,
			Media:         append([]GrokMedia(nil), media...),
			AttachmentIDs: append([]string(nil), attIDs...),
			TurnMessageID: m.ID,
		}, claimed)
		if stageErr != nil {
			bubbleMu.Lock()
			if rowKey != "" {
				failedBubbleKeys[rowKey] = true
			}
			if emitBubbleErr == nil {
				emitBubbleErr = stageErr
			}
			bubbleMu.Unlock()
			return
		}
		delivered, err := h.executeStagedPendingDelivery(ctx, staged, claimed, "streamed bubble delivery error")
		if !delivered {
			bubbleMu.Lock()
			if rowKey != "" {
				failedBubbleKeys[rowKey] = true
			}
			if emitBubbleErr == nil {
				emitBubbleErr = err
			}
			bubbleMu.Unlock()
			return
		}
		bubbleMu.Lock()
		streamedCount++
		if rowKey != "" {
			turnDeliveredKeys[rowKey] = true
			delete(failedBubbleKeys, rowKey)
		}
		bubbleMu.Unlock()
	}

	endTurn := h.beginActiveTurn(botName)
	defer endTurn()

	h.interruptEvent.Clear()
	var activityLease *ActivityLease
	if h.Activity != nil && strings.TrimSpace(replyFromID) != "" {
		activityLease = h.Activity.Begin(ctx, replyFromID, botName+" 처리 중…")
		defer h.Activity.End(context.Background(), activityLease)
	} else {
		h.reportActivity(replyFromID, "working", botName+" 처리 중…")
	}
	res, err := h.Driver.SendAndWait(ctx, botName, prompt, GrokSendOptions{
		OnProgress: func(detail string) {
			if activityLease != nil {
				h.Activity.Update(replyFromID, detail)
			} else {
				h.reportActivity(replyFromID, "working", detail)
			}
		},
		OnBubble:       emitBubble,
		FilePaths:      append([]string(nil), localFiles...),
		InterruptEvent: h.interruptEvent,
	})
	if err != nil {
		if activityLease == nil {
			h.reportActivity(replyFromID, "idle", "")
		}
		_ = h.sendGrokMessage(ctx, replyFromID, targetToID, fmt.Sprintf("⚠️ [%s] 처리 중 오류: %v", botName, err), targetRoomID, attachReplyTo, nil)
		_ = h.saveState()
		return
	}
	if currRoom != "" {
		h.setLastRoomForBot(botName, currRoom)
	}
	bubbleMu.Lock()
	localEmitErr := emitBubbleErr
	localStreamedCount := streamedCount
	localBubbleAttemptedCount := bubbleAttemptedCount
	localStreamedTexts := append([]string(nil), streamedTexts...)
	localTurnDelivered := make(map[string]bool, len(turnDeliveredKeys))
	for k, v := range turnDeliveredKeys {
		localTurnDelivered[k] = v
	}
	localFailedKeys := make(map[string]bool, len(failedBubbleKeys))
	for k, v := range failedBubbleKeys {
		localFailedKeys[k] = v
	}
	bubbleMu.Unlock()
	if localEmitErr != nil {
		h.log("streamed bubble delivery warning: " + localEmitErr.Error())
	}
	if res == nil {
		res = &GrokSendResult{}
	}
	if isHuman && fromID != "" {
		turnOutputs := append([]string(nil), localStreamedTexts...)
		if txt := strings.TrimSpace(res.Text); txt != "" {
			turnOutputs = append(turnOutputs, txt)
		}
		if len(turnOutputs) > 0 {
			h.recordPeerOriginForActiveTurn(ctx, botName, replyFromID, activeHumanRoute, turnOutputs...)
		}
	}
	wasInterrupted := res.Interrupted || h.interruptEvent.IsSet()
	if wasInterrupted {
		h.interruptEvent.Clear()
	}
	h.recordDeliveredKeys(botName, res.BeforeKeys)
	h.mu.Lock()
	h.seededBots[botName] = true
	h.mu.Unlock()

	sendTurnReply := func(logPrefix string) {
		if len(res.DeliveredKeys) == 0 && localBubbleAttemptedCount > 0 {
			return
		}
		handledBubbleKeys := make(map[string]bool, len(localTurnDelivered)+len(localFailedKeys))
		for k, v := range localTurnDelivered {
			if v {
				handledBubbleKeys[k] = true
			}
		}
		for k, v := range localFailedKeys {
			if v {
				handledBubbleKeys[k] = true
			}
		}
		claimedKeys, canSend := h.claimTurnKeys(botName, res.DeliveredKeys, handledBubbleKeys)
		if !canSend {
			return
		}
		attIDs := h.uploadRowMedia(ctx, replyFromID, res.Media)
		cleanText := strings.TrimSpace(res.Text)
		if cleanText == "" && len(attIDs) == 0 {
			h.releaseRowKeyClaims(botName, claimedKeys)
			return
		}
		pendingKey := ""
		var rowKeys []string
		if len(claimedKeys) > 0 {
			pendingKey = claimedKeys[0]
			rowKeys = append([]string(nil), claimedKeys...)
		} else if m.ID != 0 {
			pendingKey = fmt.Sprintf("turn:%d", m.ID)
		} else {
			pendingKey = fmt.Sprintf("turn:%d", h.now().UnixNano())
		}
		staged, stageErr := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
			BotName:       botName,
			RowKey:        pendingKey,
			RowKeys:       rowKeys,
			FromID:        replyFromID,
			ToID:          targetToID,
			RoomID:        targetRoomID,
			ReplyToID:     attachReplyTo,
			Text:          cleanText,
			Media:         append([]GrokMedia(nil), res.Media...),
			AttachmentIDs: append([]string(nil), attIDs...),
			TurnMessageID: m.ID,
		}, claimedKeys)
		if stageErr != nil {
			return
		}
		_, _ = h.executeStagedPendingDelivery(ctx, staged, claimedKeys, logPrefix)
	}

	if wasInterrupted {
		if localStreamedCount == 0 && (strings.TrimSpace(res.Text) != "" || len(res.Media) > 0) {
			sendTurnReply("interrupted reply delivery error")
		} else if localStreamedCount > 0 {
			succeeded := make([]string, 0, len(res.DeliveredKeys))
			for _, k := range res.DeliveredKeys {
				k = strings.TrimSpace(k)
				if k != "" && !localFailedKeys[k] {
					succeeded = append(succeeded, k)
				}
			}
			h.recordDeliveredKeys(botName, succeeded)
		}
		stopReply := int64(0)
		if localStreamedCount == 0 && strings.TrimSpace(res.Text) == "" && len(res.Media) == 0 {
			stopReply = attachReplyTo
		}
		_ = h.sendGrokMessage(ctx, replyFromID, targetToID, fmt.Sprintf("⏹ [%s] 현재 작업을 중단했습니다.", botName), targetRoomID, stopReply, nil)
	} else if res.IsReactionOnly && botDM {
		h.recordDeliveredKeys(botName, res.DeliveredKeys)
		h.log(fmt.Sprintf("reaction-only ack (%s) to bot %s — closed cleanly without echo", res.Text, fromID))
	} else if localStreamedCount == 0 && (strings.TrimSpace(res.Text) != "" || len(res.Media) > 0) {
		sendTurnReply("reply delivery error")
	} else if localStreamedCount > 0 {
		succeeded := make([]string, 0, len(res.DeliveredKeys))
		for _, k := range res.DeliveredKeys {
			k = strings.TrimSpace(k)
			if k != "" && !localFailedKeys[k] {
				succeeded = append(succeeded, k)
			}
		}
		h.recordDeliveredKeys(botName, succeeded)
	}
	if activityLease == nil {
		h.reportActivity(replyFromID, "idle", "")
	}
	_ = h.saveState()
}

type grokSyncMessageHandler struct {
	host *DynamicGrokBotHost
}

func (g *grokSyncMessageHandler) HandleMessages(ctx context.Context, msgs []hub.Message) error {
	for _, m := range msgs {
		g.host.processMessage(ctx, m)
	}
	return nil
}

func (g *grokSyncMessageHandler) Interrupt(reason string) {
	g.host.interruptEvent.Set()
}

func (h *DynamicGrokBotHost) ensureAsyncDispatcher() *AsyncDispatcher {
	if !h.Async.Enabled {
		return nil
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.dispatcher == nil {
		cfg := h.Async
		cfg.Enabled = true
		// CDP drives a single browser tab; keep async non-blocking reception + ack/split
		// while serializing actual browser tab turns unless explicitly overridden.
		if cfg.MaxConcurrentRooms <= 0 {
			cfg.MaxConcurrentRooms = 1
		}
		if cfg.Hub == nil {
			cfg.Hub = h.Hub
		}
		if cfg.Activity == nil {
			cfg.Activity = h.Activity
		}
		if cfg.Logger == nil {
			cfg.Logger = h.Logger
		}
		if cfg.ResponderID == nil {
			cfg.ResponderID = func(m hub.Message) string {
				if id := strings.TrimSpace(m.ToID); id != "" && !strings.EqualFold(id, "all") {
					return id
				}
				return h.PeerID()
			}
		}
		h.dispatcher = NewAsyncDispatcher(&grokSyncMessageHandler{host: h}, cfg)
	}
	return h.dispatcher
}

func (h *DynamicGrokBotHost) HandleMessages(ctx context.Context, msgs []hub.Message) error {
	if disp := h.ensureAsyncDispatcher(); disp != nil {
		return disp.HandleMessages(ctx, msgs)
	}
	for _, m := range msgs {
		h.processMessage(ctx, m)
	}
	return nil
}

func (h *DynamicGrokBotHost) Interrupt(reason string) {
	h.mu.RLock()
	disp := h.dispatcher
	h.mu.RUnlock()
	if disp != nil {
		disp.Interrupt(reason)
		return
	}
	h.interruptEvent.Set()
}

func (h *DynamicGrokBotHost) seenIDsSnapshot() map[int64]bool {
	h.mu.RLock()
	defer h.mu.RUnlock()
	out := make(map[int64]bool, len(h.state.SeenMessageIDs))
	for _, id := range h.state.SeenMessageIDs {
		out[id] = true
	}
	return out
}

func (h *DynamicGrokBotHost) markSeen(ids ...int64) {
	h.mu.Lock()
	seen := map[int64]bool{}
	for _, id := range h.state.SeenMessageIDs {
		seen[id] = true
	}
	for _, id := range ids {
		if id != 0 {
			seen[id] = true
		}
	}
	vals := make([]int64, 0, len(seen))
	for id := range seen {
		vals = append(vals, id)
	}
	sort.Slice(vals, func(i, j int) bool { return vals[i] < vals[j] })
	if len(vals) > 500 {
		vals = vals[len(vals)-500:]
	}
	h.state.SeenMessageIDs = vals
	h.stateRev++
	h.mu.Unlock()
}

func (h *DynamicGrokBotHost) processInterruptSeq(peerID string, seq int64) bool {
	if seq <= 0 {
		return false
	}
	if peerID == "" {
		peerID = h.PeerID()
	}
	h.mu.Lock()
	if seq <= h.interruptSeqs[peerID] {
		h.mu.Unlock()
		return false
	}
	h.interruptSeqs[peerID] = seq
	h.mu.Unlock()
	h.interruptEvent.Set()
	return true
}

func (h *DynamicGrokBotHost) handleHubInterrupts(resp *hub.PollResponse) {
	if resp == nil {
		return
	}
	interrupted := false
	if resp.InterruptSeq > 0 {
		interrupted = h.processInterruptSeq(h.PeerID(), resp.InterruptSeq) || interrupted
	}
	for pid, seq := range resp.Interrupts {
		interrupted = h.processInterruptSeq(pid, seq) || interrupted
	}
	if interrupted || h.interruptEvent.IsSet() {
		h.Driver.Interrupt(context.Background())
		h.interruptEvent.Clear()
		h.reportActivity(h.PeerID(), "idle", "")
	}
}

func (h *DynamicGrokBotHost) PollOnce(ctx context.Context) (int, error) {
	hostID := h.PeerID()
	if hostID == "" {
		return 0, errors.New("grokbot host is not registered")
	}
	h.mu.RLock()
	lastRefresh := h.lastAgentRefresh
	h.mu.RUnlock()
	if time.Since(lastRefresh) >= DefaultGrokBotAgentRefreshSec {
		if err := h.refreshAgentsWithPeers(ctx, true); err == nil {
			if hb, err := h.heartbeatWithID(ctx, hostID); err == nil && hb.UpdateRequested {
				h.triggerUpdate()
			}
		}
	}
	var resp hub.PollResponse
	body := map[string]any{"id": hostID, "mark_delivered": false, "bridge_mode": "cloud"}
	if err := h.Hub.JSON(ctx, "POST", "/poll-messages", body, &resp); err != nil {
		return 0, err
	}
	h.handleHubInterrupts(&resp)
	seen := h.seenIDsSnapshot()
	unseen := []hub.Message{}
	newIDs := []int64{}
	for _, msg := range resp.Messages {
		if msg.ID != 0 && seen[msg.ID] {
			_ = h.Hub.MarkMessageDelivered(ctx, msg.ID)
			continue
		}
		unseen = append(unseen, msg)
		if msg.ID != 0 {
			newIDs = append(newIDs, msg.ID)
		}
	}
	if len(newIDs) > 0 {
		h.markSeen(newIDs...)
	}
	coalesced := coalesceGrokBotMessages(unseen, hostID)
	handled := 0
	disp := h.ensureAsyncDispatcher()
	for _, msg := range coalesced {
		if disp != nil {
			_ = disp.HandleMessages(ctx, []hub.Message{msg})
		} else {
			h.processMessage(ctx, msg)
		}
		for _, id := range grokCoalescedMessageIDs(msg) {
			_ = h.Hub.MarkMessageDelivered(ctx, id)
		}
		handled++
	}
	_ = h.saveState()
	return handled, nil
}

func grokAssistantSignature(row GrokAssistantRow) string {
	media := make([]string, 0, len(row.Media))
	for _, item := range row.Media {
		media = append(media, item.Src)
	}
	return strings.TrimSpace(row.Text) + "|" + strings.Join(media, "|")
}

func (h *DynamicGrokBotHost) clearFollowupPendingLocked(botName string) {
	prefix := botName + "\x00"
	for pkey := range h.followupPending {
		if strings.HasPrefix(pkey, prefix) {
			delete(h.followupPending, pkey)
		}
	}
}

func (h *DynamicGrokBotHost) hasAnyActiveTurnLocked() bool {
	for _, count := range h.activeTurns {
		if count > 0 {
			return true
		}
	}
	return false
}

func (h *DynamicGrokBotHost) beginActiveTurn(botName string) func() {
	botKey := normalizeGrokLabel(botName)
	if botKey == "" {
		botKey = "Grok Bot"
	}
	h.mu.Lock()
	if h.activeTurns == nil {
		h.activeTurns = map[string]int{}
	}
	if h.turnSeq == nil {
		h.turnSeq = map[string]uint64{}
	}
	h.activeTurns[botKey]++
	h.turnSeq[botKey]++
	h.clearFollowupPendingLocked(botKey)
	delete(h.followupBusy, botKey)
	h.mu.Unlock()
	var once sync.Once
	return func() {
		once.Do(func() {
			h.mu.Lock()
			h.clearFollowupPendingLocked(botKey)
			delete(h.followupBusy, botKey)
			if h.activeTurns != nil {
				if h.activeTurns[botKey] <= 1 {
					delete(h.activeTurns, botKey)
				} else {
					h.activeTurns[botKey]--
				}
			}
			if h.turnSeq == nil {
				h.turnSeq = map[string]uint64{}
			}
			h.turnSeq[botKey]++
			h.mu.Unlock()
		})
	}
}

func (h *DynamicGrokBotHost) isDeliveredKeyLocked(botName, key string) bool {
	for _, existing := range h.state.DeliveredKeys[botName] {
		if existing == key {
			return true
		}
	}
	return false
}

func (h *DynamicGrokBotHost) isPendingRowKeyLocked(botName, key string) bool {
	botName = normalizeGrokLabel(botName)
	key = strings.TrimSpace(key)
	if botName == "" || key == "" {
		return false
	}
	byKey := h.state.PendingDeliveries[botName]
	if len(byKey) == 0 {
		return false
	}
	if _, ok := byKey[key]; ok {
		return true
	}
	for _, rec := range byKey {
		for _, rk := range rec.RowKeys {
			if rk == key {
				return true
			}
		}
	}
	return false
}

func (h *DynamicGrokBotHost) isUnknownRowKeyLocked(botName, key string) bool {
	botName = normalizeGrokLabel(botName)
	key = strings.TrimSpace(key)
	if botName == "" || key == "" {
		return false
	}
	byKey := h.state.UnknownDeliveries[botName]
	if len(byKey) == 0 {
		return false
	}
	if _, ok := byKey[key]; ok {
		return true
	}
	for _, rec := range byKey {
		for _, rk := range rec.RowKeys {
			if rk == key {
				return true
			}
		}
	}
	return false
}

func (h *DynamicGrokBotHost) recordDeliveredKeysLocked(botName string, keys []string) {
	botName = normalizeGrokLabel(botName)
	if botName == "" || len(keys) == 0 {
		return
	}
	if h.state.DeliveredKeys == nil {
		h.state.DeliveredKeys = map[string][]string{}
	}
	cur := append([]string(nil), h.state.DeliveredKeys[botName]...)
	existing := map[string]bool{}
	for _, key := range cur {
		existing[key] = true
	}
	for _, key := range keys {
		key = strings.TrimSpace(key)
		if key == "" || existing[key] {
			continue
		}
		if h.isPendingRowKeyLocked(botName, key) || h.isUnknownRowKeyLocked(botName, key) {
			continue
		}
		existing[key] = true
		cur = append(cur, key)
	}
	if len(cur) > 500 {
		cur = cur[len(cur)-500:]
	}
	h.state.DeliveredKeys[botName] = cur
	h.stateRev++
}

func (h *DynamicGrokBotHost) removeDeliveredKeysLocked(botName string, keys []string) {
	botName = normalizeGrokLabel(botName)
	if botName == "" || len(keys) == 0 {
		return
	}
	cur := h.state.DeliveredKeys[botName]
	if len(cur) == 0 {
		return
	}
	drop := map[string]bool{}
	for _, k := range keys {
		k = strings.TrimSpace(k)
		if k != "" {
			drop[k] = true
		}
	}
	if len(drop) == 0 {
		return
	}
	filtered := make([]string, 0, len(cur))
	for _, k := range cur {
		if !drop[k] {
			filtered = append(filtered, k)
		}
	}
	h.state.DeliveredKeys[botName] = filtered
	h.stateRev++
}

func (h *DynamicGrokBotHost) releaseRowKeyClaimsLocked(botKey string, keys []string) {
	if byKey := h.claimedKeys[botKey]; byKey != nil {
		for _, k := range keys {
			k = strings.TrimSpace(k)
			if k != "" {
				delete(byKey, k)
			}
		}
		if len(byKey) == 0 {
			delete(h.claimedKeys, botKey)
		}
	}
}

// stageAndPersistPendingDelivery durably records an outbound delivery intent
// (including its stable per-delivery idempotency_key) into bridge-state.json
// BEFORE any HTTP POST /send-message is sent. If saveState fails, it rolls
// back the staged entry, releases claims, and fails closed so zero network
// sends occur without durable outbox state.
func (h *DynamicGrokBotHost) stageAndPersistPendingDelivery(rec GrokPendingDelivery, claimed []string) (GrokPendingDelivery, error) {
	botKey := normalizeGrokLabel(rec.BotName)
	if botKey == "" {
		botKey = "Grok Bot"
	}
	rowKey := strings.TrimSpace(rec.RowKey)
	rec.BotName = botKey
	rec.RowKey = rowKey
	rec.FromID = strings.TrimSpace(rec.FromID)
	rec.ToID = strings.TrimSpace(rec.ToID)
	rec.RoomID = strings.TrimSpace(rec.RoomID)
	rec.Text = strings.TrimSpace(rec.Text)
	rec.RowKeys = cleanGrokRowKeys(rec.RowKeys)
	rec.AttachmentIDs = cleanGrokRowKeys(rec.AttachmentIDs)
	rec.Media = append([]GrokMedia(nil), rec.Media...)
	if rowKey == "" || rec.FromID == "" || rec.ToID == "" || (rec.Text == "" && len(rec.Media) == 0 && len(rec.AttachmentIDs) == 0) {
		h.releaseRowKeyClaims(botKey, claimed)
		return rec, errors.New("invalid pending delivery payload")
	}

	var prevRec GrokPendingDelivery
	var hadPrev bool
	h.mu.Lock()
	if h.state.PendingDeliveries == nil {
		h.state.PendingDeliveries = map[string]map[string]GrokPendingDelivery{}
	}
	if h.state.PendingDeliveries[botKey] == nil {
		h.state.PendingDeliveries[botKey] = map[string]GrokPendingDelivery{}
	}
	if existing, ok := h.state.PendingDeliveries[botKey][rowKey]; ok {
		prevRec = cloneGrokPendingDelivery(existing)
		hadPrev = true
		if strings.TrimSpace(existing.IdempotencyKey) != "" {
			rec.IdempotencyKey = strings.TrimSpace(existing.IdempotencyKey)
		}
		if existing.CreatedAt != "" {
			rec.CreatedAt = existing.CreatedAt
		}
		rec.Attempts = existing.Attempts
	}
	if strings.TrimSpace(rec.IdempotencyKey) == "" {
		seq := h.deliverySeq.Add(1)
		rec.IdempotencyKey = buildGrokIdempotencyKey(rec.FromID, botKey, rowKey, seq)
	}
	if rec.CreatedAt == "" {
		rec.CreatedAt = h.now().Format(time.RFC3339Nano)
	}
	h.state.PendingDeliveries[botKey][rowKey] = cloneGrokPendingDelivery(rec)
	protected := append([]string{rowKey}, rec.RowKeys...)
	h.removeDeliveredKeysLocked(botKey, protected)
	for _, k := range protected {
		delete(h.followupPending, botKey+"\x00"+k)
	}
	h.stateRev++
	h.mu.Unlock()

	if err := h.saveState(); err != nil {
		h.mu.Lock()
		if curMap := h.state.PendingDeliveries[botKey]; curMap != nil {
			if hadPrev {
				curMap[rowKey] = prevRec
			} else {
				delete(curMap, rowKey)
				if len(curMap) == 0 {
					delete(h.state.PendingDeliveries, botKey)
				}
			}
			h.stateRev++
		}
		h.releaseRowKeyClaimsLocked(botKey, claimed)
		h.mu.Unlock()
		h.log(fmt.Sprintf("CRITICAL: refusing to send %s/%s (pre-send durable outbox save failed): %v", botKey, rowKey, err))
		return rec, err
	}
	return rec, nil
}

func (h *DynamicGrokBotHost) executeStagedPendingDelivery(ctx context.Context, rec GrokPendingDelivery, claimed []string, logPrefix string) (bool, error) {
	botKey := normalizeGrokLabel(rec.BotName)
	if botKey == "" {
		botKey = "Grok Bot"
	}
	res := h.sendGrokMessageTracked(ctx, rec.FromID, rec.ToID, rec.Text, rec.RoomID, rec.ReplyToID, rec.AttachmentIDs, rec.IdempotencyKey)
	switch res.Outcome {
	case grokSendOutcomeDelivered:
		h.mu.Lock()
		if curMap := h.state.PendingDeliveries[botKey]; curMap != nil {
			delete(curMap, rec.RowKey)
			if len(curMap) == 0 {
				delete(h.state.PendingDeliveries, botKey)
			}
		}
		if len(rec.RowKeys) > 0 {
			h.recordDeliveredKeysLocked(botKey, rec.RowKeys)
		}
		for _, ck := range append([]string{rec.RowKey}, rec.RowKeys...) {
			ck = strings.TrimSpace(ck)
			if ck != "" {
				delete(h.followupPending, botKey+"\x00"+ck)
			}
		}
		h.releaseRowKeyClaimsLocked(botKey, claimed)
		h.stateRev++
		h.mu.Unlock()
		_ = h.saveState()
		return true, nil

	case grokSendOutcomeConflict:
		errText := "idempotency_key_conflict"
		if res.Err != nil {
			errText = res.Err.Error()
		}
		h.recordUnknownAndReleaseClaims(GrokUnknownDelivery{
			BotName:        botKey,
			RowKey:         rec.RowKey,
			RowKeys:        append([]string(nil), rec.RowKeys...),
			IdempotencyKey: rec.IdempotencyKey,
			FromID:         rec.FromID,
			ToID:           rec.ToID,
			RoomID:         rec.RoomID,
			ReplyToID:      rec.ReplyToID,
			TurnMessageID:  rec.TurnMessageID,
			LastError:      errText,
			Reason:         "idempotency_key_conflict",
		}, claimed)
		_ = h.saveState()
		h.log(fmt.Sprintf("WARNING: unknown delivery recorded [reason=idempotency_key_conflict] bot=%s row_key=%s room=%s reply_to=%d idempotency_key=%s unknown_count=%d err=%s",
			botKey, rec.RowKey, rec.RoomID, rec.ReplyToID, rec.IdempotencyKey, h.UnknownDeliveryCount(), errText))
		return false, res.Err

	case grokSendOutcomeDefiniteFailure:
		errText := "send failed"
		if res.Err != nil {
			errText = res.Err.Error()
		}
		h.mu.Lock()
		if curMap := h.state.PendingDeliveries[botKey]; curMap != nil {
			if existing, ok := curMap[rec.RowKey]; ok {
				existing.Attempts++
				existing.LastError = errText
				if len(existing.AttachmentIDs) == 0 && len(rec.AttachmentIDs) > 0 {
					existing.AttachmentIDs = append([]string(nil), rec.AttachmentIDs...)
				}
				curMap[rec.RowKey] = existing
				h.stateRev++
			}
		}
		h.releaseRowKeyClaimsLocked(botKey, claimed)
		h.mu.Unlock()
		h.log(logPrefix + ": " + errText)
		_ = h.saveState()
		return false, res.Err

	default: // grokSendOutcomeAmbiguous
		errText := "ambiguous delivery outcome"
		if res.Err != nil {
			errText = res.Err.Error()
		}
		idempotentHub := h.HubSupportsSendIdempotency()
		if idempotentHub && rec.IdempotencyKey != "" && rec.Attempts+1 < maxGrokIdempotentPendingAttempts {
			h.mu.Lock()
			if curMap := h.state.PendingDeliveries[botKey]; curMap != nil {
				if existing, ok := curMap[rec.RowKey]; ok {
					existing.Attempts++
					existing.LastError = errText
					if len(existing.AttachmentIDs) == 0 && len(rec.AttachmentIDs) > 0 {
						existing.AttachmentIDs = append([]string(nil), rec.AttachmentIDs...)
					}
					curMap[rec.RowKey] = existing
					h.stateRev++
				}
			}
			h.releaseRowKeyClaimsLocked(botKey, claimed)
			h.mu.Unlock()
			h.log(fmt.Sprintf("%s (ambiguous failure on idempotent hub; queued for safe replay with idempotency_key=%s): %s",
				logPrefix, rec.IdempotencyKey, errText))
			_ = h.saveState()
			return false, res.Err
		}
		reason := "ambiguous_legacy_hub"
		if idempotentHub {
			reason = "idempotent_retries_exhausted"
		}
		h.recordUnknownAndReleaseClaims(GrokUnknownDelivery{
			BotName:        botKey,
			RowKey:         rec.RowKey,
			RowKeys:        append([]string(nil), rec.RowKeys...),
			IdempotencyKey: rec.IdempotencyKey,
			FromID:         rec.FromID,
			ToID:           rec.ToID,
			RoomID:         rec.RoomID,
			ReplyToID:      rec.ReplyToID,
			TurnMessageID:  rec.TurnMessageID,
			LastError:      errText,
			Reason:         reason,
		}, claimed)
		_ = h.saveState()
		h.log(fmt.Sprintf("WARNING: unknown delivery recorded [reason=%s] bot=%s row_key=%s room=%s reply_to=%d idempotency_key=%s unknown_count=%d err=%s",
			reason, botKey, rec.RowKey, rec.RoomID, rec.ReplyToID, rec.IdempotencyKey, h.UnknownDeliveryCount(), errText))
		return false, res.Err
	}
}

func (h *DynamicGrokBotHost) recordUnknownAndReleaseClaims(rec GrokUnknownDelivery, claimed []string) {
	botKey := normalizeGrokLabel(rec.BotName)
	if botKey == "" {
		botKey = "Grok Bot"
	}
	rowKey := strings.TrimSpace(rec.RowKey)
	rec.BotName = botKey
	rec.RowKey = rowKey
	rec.FromID = strings.TrimSpace(rec.FromID)
	rec.ToID = strings.TrimSpace(rec.ToID)
	rec.RoomID = strings.TrimSpace(rec.RoomID)
	rec.RowKeys = cleanGrokRowKeys(rec.RowKeys)
	if rec.RecordedAt == "" {
		rec.RecordedAt = h.now().Format(time.RFC3339Nano)
	}

	h.mu.Lock()
	defer h.mu.Unlock()
	if rowKey != "" {
		if h.state.UnknownDeliveries == nil {
			h.state.UnknownDeliveries = map[string]map[string]GrokUnknownDelivery{}
		}
		if h.state.UnknownDeliveries[botKey] == nil {
			h.state.UnknownDeliveries[botKey] = map[string]GrokUnknownDelivery{}
		}
		h.state.UnknownDeliveries[botKey][rowKey] = cloneGrokUnknownDelivery(rec)
		if byKey := h.state.PendingDeliveries[botKey]; byKey != nil {
			delete(byKey, rowKey)
			if len(byKey) == 0 {
				delete(h.state.PendingDeliveries, botKey)
			}
		}
		protected := append([]string{rowKey}, rec.RowKeys...)
		h.removeDeliveredKeysLocked(botKey, protected)
		for _, k := range protected {
			delete(h.followupPending, botKey+"\x00"+k)
		}
		h.stateRev++
	}
	h.releaseRowKeyClaimsLocked(botKey, claimed)
}

func (h *DynamicGrokBotHost) isRowKeyClaimedLocked(botName, key string) bool {
	byKey := h.claimedKeys[botName]
	return byKey != nil && byKey[key]
}

func (h *DynamicGrokBotHost) tryClaimTurnRowKey(botName, key string) bool {
	botKey := normalizeGrokLabel(botName)
	key = strings.TrimSpace(key)
	if botKey == "" || key == "" {
		return true
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.isRowKeyClaimedLocked(botKey, key) {
		return false
	}
	if h.claimedKeys == nil {
		h.claimedKeys = map[string]map[string]bool{}
	}
	if h.claimedKeys[botKey] == nil {
		h.claimedKeys[botKey] = map[string]bool{}
	}
	h.claimedKeys[botKey][key] = true
	return true
}

func (h *DynamicGrokBotHost) claimTurnKeys(botName string, keys []string, turnDelivered map[string]bool) ([]string, bool) {
	botKey := normalizeGrokLabel(botName)
	clean := make([]string, 0, len(keys))
	seen := map[string]bool{}
	for _, k := range keys {
		k = strings.TrimSpace(k)
		if k != "" && !seen[k] {
			seen[k] = true
			clean = append(clean, k)
		}
	}
	if botKey == "" || len(clean) == 0 {
		return nil, true
	}
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.claimedKeys == nil {
		h.claimedKeys = map[string]map[string]bool{}
	}
	if h.claimedKeys[botKey] == nil {
		h.claimedKeys[botKey] = map[string]bool{}
	}
	claimed := make([]string, 0, len(clean))
	for _, k := range clean {
		if turnDelivered[k] || h.isRowKeyClaimedLocked(botKey, k) {
			continue
		}
		h.claimedKeys[botKey][k] = true
		claimed = append(claimed, k)
	}
	if len(claimed) == 0 {
		return nil, false
	}
	return claimed, true
}

func (h *DynamicGrokBotHost) releaseRowKeyClaim(botName, key string) {
	h.releaseRowKeyClaims(botName, []string{key})
}

func (h *DynamicGrokBotHost) releaseRowKeyClaims(botName string, keys []string) {
	botKey := normalizeGrokLabel(botName)
	if botKey == "" || len(keys) == 0 {
		return
	}
	h.mu.Lock()
	h.releaseRowKeyClaimsLocked(botKey, keys)
	h.mu.Unlock()
}

func (h *DynamicGrokBotHost) RetryPendingDeliveries(ctx context.Context) int {
	if h.PeerID() == "" {
		return 0
	}
	h.mu.RLock()
	if h.hasAnyActiveTurnLocked() {
		h.mu.RUnlock()
		return 0
	}
	seqBefore := make(map[string]uint64, len(h.turnSeq))
	for k, v := range h.turnSeq {
		seqBefore[k] = v
	}
	h.mu.RUnlock()
	return h.retryPendingDeliveries(ctx, seqBefore)
}

func (h *DynamicGrokBotHost) retryPendingDeliveries(ctx context.Context, seqBefore map[string]uint64) int {
	type pendingRef struct {
		botName   string
		rowKey    string
		createdAt string
	}
	h.mu.RLock()
	refs := []pendingRef{}
	for botName, byKey := range h.state.PendingDeliveries {
		for rowKey, rec := range byKey {
			refs = append(refs, pendingRef{botName: botName, rowKey: rowKey, createdAt: rec.CreatedAt})
		}
	}
	h.mu.RUnlock()
	if len(refs) == 0 {
		return 0
	}
	sort.Slice(refs, func(i, j int) bool {
		if refs[i].createdAt != refs[j].createdAt {
			return refs[i].createdAt < refs[j].createdAt
		}
		if refs[i].botName != refs[j].botName {
			return refs[i].botName < refs[j].botName
		}
		return refs[i].rowKey < refs[j].rowKey
	})

	sent := 0
	for _, ref := range refs {
		if ctx.Err() != nil {
			break
		}
		var rec GrokPendingDelivery
		var claimKeys []string
		h.mu.Lock()
		if h.activeTurns[ref.botName] > 0 || (seqBefore != nil && h.turnSeq[ref.botName] != seqBefore[ref.botName]) {
			h.mu.Unlock()
			continue
		}
		byKey := h.state.PendingDeliveries[ref.botName]
		cur, ok := byKey[ref.rowKey]
		if !ok {
			h.mu.Unlock()
			continue
		}
		claimKeys = cleanGrokRowKeys(append([]string{cur.RowKey}, cur.RowKeys...))
		conflict := false
		for _, ck := range claimKeys {
			if h.isRowKeyClaimedLocked(ref.botName, ck) {
				conflict = true
				break
			}
		}
		if conflict {
			h.mu.Unlock()
			continue
		}
		if h.claimedKeys == nil {
			h.claimedKeys = map[string]map[string]bool{}
		}
		if h.claimedKeys[ref.botName] == nil {
			h.claimedKeys[ref.botName] = map[string]bool{}
		}
		for _, ck := range claimKeys {
			h.claimedKeys[ref.botName][ck] = true
		}
		rec = cloneGrokPendingDelivery(cur)
		h.mu.Unlock()

		attIDs := append([]string(nil), rec.AttachmentIDs...)
		if len(attIDs) == 0 && len(rec.Media) > 0 && h.Driver != nil {
			attIDs = h.uploadRowMedia(ctx, rec.FromID, rec.Media)
			if len(attIDs) > 0 {
				h.mu.Lock()
				if curMap := h.state.PendingDeliveries[ref.botName]; curMap != nil {
					if existing, ok := curMap[ref.rowKey]; ok {
						existing.AttachmentIDs = append([]string(nil), attIDs...)
						curMap[ref.rowKey] = existing
						rec.AttachmentIDs = append([]string(nil), attIDs...)
						h.stateRev++
					}
				}
				h.mu.Unlock()
				if saveErr := h.saveState(); saveErr != nil {
					h.releaseRowKeyClaims(ref.botName, claimKeys)
					h.log(fmt.Sprintf("CRITICAL: refusing to retry %s/%s (pre-send attachment persistence failed): %v", ref.botName, ref.rowKey, saveErr))
					continue
				}
			}
		}
		if strings.TrimSpace(rec.Text) == "" && len(attIDs) == 0 {
			h.mu.Lock()
			if curMap := h.state.PendingDeliveries[ref.botName]; curMap != nil {
				delete(curMap, ref.rowKey)
				if len(curMap) == 0 {
					delete(h.state.PendingDeliveries, ref.botName)
				}
				h.stateRev++
			}
			h.releaseRowKeyClaimsLocked(ref.botName, claimKeys)
			h.mu.Unlock()
			_ = h.saveState()
			continue
		}
		if strings.TrimSpace(rec.IdempotencyKey) == "" {
			rec.IdempotencyKey = buildGrokIdempotencyKey(rec.FromID, ref.botName, rec.RowKey, 0)
			h.mu.Lock()
			if curMap := h.state.PendingDeliveries[ref.botName]; curMap != nil {
				if existing, ok := curMap[ref.rowKey]; ok {
					existing.IdempotencyKey = rec.IdempotencyKey
					curMap[ref.rowKey] = existing
					h.stateRev++
				}
			}
			h.mu.Unlock()
			if saveErr := h.saveState(); saveErr != nil {
				h.releaseRowKeyClaims(ref.botName, claimKeys)
				h.log(fmt.Sprintf("CRITICAL: refusing to retry %s/%s (pre-send idempotency_key persistence failed): %v", ref.botName, ref.rowKey, saveErr))
				continue
			}
		}
		rec.AttachmentIDs = attIDs
		if ok, _ := h.executeStagedPendingDelivery(ctx, rec, claimKeys, fmt.Sprintf("pending delivery retry failed for %s/%s", ref.botName, ref.rowKey)); ok {
			sent++
		}
	}
	return sent
}

func (h *DynamicGrokBotHost) SeedActiveBot(ctx context.Context) {
	if h.Driver == nil {
		return
	}
	botName, assistants, _, _, err := h.Driver.SnapshotActiveBot(ctx)
	if err != nil {
		return
	}
	botName = normalizeGrokLabel(botName)
	if botName == "" {
		botName = "Grok Bot"
	}
	keys := []string{}
	for _, row := range assistants {
		if row.Key != "" {
			keys = append(keys, row.Key)
		}
	}
	h.recordDeliveredKeys(botName, keys)
	h.mu.Lock()
	h.seededBots[botName] = true
	h.mu.Unlock()
	_ = h.saveState()
}

func (h *DynamicGrokBotHost) PollFollowups(ctx context.Context, stable time.Duration) int {
	if h.PeerID() == "" || h.Driver == nil {
		return 0
	}
	if stable <= 0 {
		stable = 2200 * time.Millisecond
	}
	h.mu.RLock()
	if h.hasAnyActiveTurnLocked() {
		h.mu.RUnlock()
		return 0
	}
	seqBefore := make(map[string]uint64, len(h.turnSeq))
	for k, v := range h.turnSeq {
		seqBefore[k] = v
	}
	h.mu.RUnlock()

	retried := h.retryPendingDeliveries(ctx, seqBefore)

	botName, assistants, busy, busyLabel, err := h.Driver.SnapshotActiveBot(ctx)
	if err != nil {
		return retried
	}
	botName = normalizeGrokLabel(botName)
	if botName == "" {
		botName = "Grok Bot"
	}
	turnInterrupted := func() bool {
		h.mu.RLock()
		defer h.mu.RUnlock()
		return h.activeTurns[botName] > 0 || h.turnSeq[botName] != seqBefore[botName]
	}
	if turnInterrupted() {
		return retried
	}
	h.mu.RLock()
	seeded := h.seededBots[botName]
	h.mu.RUnlock()
	if !seeded {
		if turnInterrupted() {
			return retried
		}
		keys := []string{}
		for _, row := range assistants {
			if row.Key != "" {
				keys = append(keys, row.Key)
			}
		}
		h.recordDeliveredKeys(botName, keys)
		h.mu.Lock()
		h.seededBots[botName] = true
		h.mu.Unlock()
		_ = h.saveState()
		return retried
	}
	peerID := h.resolvePeerForBot(botName)
	if peerID != "" {
		if busy {
			detail := botName + " 작업 실행 중…"
			if busyLabel != "" {
				detail = botName + ": " + busyLabel
			}
			h.mu.RLock()
			prev := h.followupBusy[botName]
			h.mu.RUnlock()
			if prev != detail {
				h.mu.Lock()
				h.followupBusy[botName] = detail
				h.mu.Unlock()
				h.reportActivity(peerID, "working", detail)
			}
		} else {
			h.mu.Lock()
			_, wasBusy := h.followupBusy[botName]
			delete(h.followupBusy, botName)
			h.mu.Unlock()
			if wasBusy {
				h.reportActivity(peerID, "idle", "")
			}
		}
	}
	h.mu.RLock()
	delivered := map[string]bool{}
	for _, key := range h.state.DeliveredKeys[botName] {
		delivered[key] = true
	}
	h.mu.RUnlock()
	now := h.now()
	maxIdx := -1
	for _, row := range assistants {
		if row.Idx > maxIdx {
			maxIdx = row.Idx
		}
	}
	sent := 0
	for _, row := range assistants {
		if turnInterrupted() {
			break
		}
		key := strings.TrimSpace(row.Key)
		txt := strings.TrimSpace(row.Text)
		if key == "" || (txt == "" && len(row.Media) == 0) || delivered[key] {
			continue
		}
		sig := grokAssistantSignature(row)
		pkey := botName + "\x00" + key
		h.mu.Lock()
		if h.activeTurns[botName] > 0 || h.turnSeq[botName] != seqBefore[botName] {
			h.mu.Unlock()
			break
		}
		if h.isDeliveredKeyLocked(botName, key) || h.isRowKeyClaimedLocked(botName, key) || h.isPendingRowKeyLocked(botName, key) || h.isUnknownRowKeyLocked(botName, key) {
			h.mu.Unlock()
			continue
		}
		prev, ok := h.followupPending[pkey]
		if !ok || prev.Signature != sig {
			h.followupPending[pkey] = grokFollowupPending{Signature: sig, ChangedAt: now}
			h.mu.Unlock()
			continue
		}
		h.mu.Unlock()
		elapsed := now.Sub(prev.ChangedAt)
		hasNewer := row.Idx < maxIdx
		ready := (!busy && elapsed >= stable) || (hasNewer && elapsed >= time.Second) || (busy && elapsed >= maxDuration(stable, 2500*time.Millisecond))
		if !ready {
			continue
		}
		if peerID == "" {
			h.log(fmt.Sprintf("follow-up deferred for %s/%s: no resolved served peer", botName, key))
			continue
		}
		toID, roomID := h.resolveFollowupRoute(ctx, botName, peerID)
		if toID == "" {
			h.log(fmt.Sprintf("follow-up deferred for %s/%s: no human route resolved", botName, key))
			continue
		}
		h.mu.Lock()
		aborted := h.activeTurns[botName] > 0 || h.turnSeq[botName] != seqBefore[botName]
		claimed := false
		if !aborted && !h.isDeliveredKeyLocked(botName, key) && !h.isRowKeyClaimedLocked(botName, key) && !h.isPendingRowKeyLocked(botName, key) && !h.isUnknownRowKeyLocked(botName, key) {
			if h.claimedKeys == nil {
				h.claimedKeys = map[string]map[string]bool{}
			}
			if h.claimedKeys[botName] == nil {
				h.claimedKeys[botName] = map[string]bool{}
			}
			h.claimedKeys[botName][key] = true
			claimed = true
		}
		h.mu.Unlock()
		if aborted {
			break
		}
		if !claimed {
			continue
		}
		attIDs := h.uploadRowMedia(ctx, peerID, row.Media)
		if txt == "" && len(attIDs) == 0 {
			h.releaseRowKeyClaim(botName, key)
			continue
		}
		if turnInterrupted() {
			h.releaseRowKeyClaim(botName, key)
			break
		}
		staged, stageErr := h.stageAndPersistPendingDelivery(GrokPendingDelivery{
			BotName:       botName,
			RowKey:        key,
			RowKeys:       []string{key},
			FromID:        peerID,
			ToID:          toID,
			RoomID:        roomID,
			ReplyToID:     0,
			Text:          txt,
			Media:         append([]GrokMedia(nil), row.Media...),
			AttachmentIDs: append([]string(nil), attIDs...),
		}, []string{key})
		if stageErr != nil {
			continue
		}
		if ok, _ := h.executeStagedPendingDelivery(ctx, staged, []string{key}, "follow-up delivery error"); ok {
			sent++
			delivered[key] = true
		}
	}
	if !turnInterrupted() {
		visible := map[string]bool{}
		for _, row := range assistants {
			visible[row.Key] = true
		}
		h.mu.Lock()
		if h.activeTurns[botName] == 0 && h.turnSeq[botName] == seqBefore[botName] {
			for pkey := range h.followupPending {
				parts := strings.SplitN(pkey, "\x00", 2)
				if len(parts) == 2 && parts[0] == botName && !visible[parts[1]] {
					delete(h.followupPending, pkey)
				}
			}
		}
		h.mu.Unlock()
	}
	return retried + sent
}

func maxDuration(a, b time.Duration) time.Duration {
	if a > b {
		return a
	}
	return b
}

func (h *DynamicGrokBotHost) Heartbeat(ctx context.Context) error {
	hostID := h.PeerID()
	if hostID == "" {
		return errors.New("grokbot host is not registered")
	}
	resp, err := h.heartbeatWithID(ctx, hostID)
	if err != nil {
		return err
	}
	if resp.Reregister {
		return h.register(ctx, false)
	}
	if resp.UpdateRequested {
		h.triggerUpdate()
	}
	return nil
}

func (h *DynamicGrokBotHost) triggerUpdate() {
	h.mu.Lock()
	if h.updateRunning {
		h.mu.Unlock()
		return
	}
	h.updateRunning = true
	h.mu.Unlock()
	go func() {
		defer func() {
			h.mu.Lock()
			h.updateRunning = false
			h.mu.Unlock()
		}()
		if h.UpdateRequestWithClient != nil {
			h.UpdateRequestWithClient(h.Hub)
		} else if h.UpdateRequest != nil {
			h.UpdateRequest()
		}
	}()
}

func (h *DynamicGrokBotHost) wake() {
	select {
	case h.wakeCh <- struct{}{}:
	default:
	}
}

func (h *DynamicGrokBotHost) handleEvent(ev hub.Event) bool {
	pid, seq, typ := ev.InterruptPayload()
	if ev.Name == "wake" && typ != "interrupt" {
		h.wake()
	}
	switch ev.Name {
	case "revoked":
		return false
	case "peer_update_requested":
		h.triggerUpdate()
		h.wake()
	case "interrupt":
		if seq > 0 {
			h.processInterruptSeq(pid, seq)
		} else {
			h.interruptEvent.Set()
		}
		h.wake()
	case "wake":
		if typ == "interrupt" {
			if seq > 0 {
				h.processInterruptSeq(pid, seq)
			} else {
				h.interruptEvent.Set()
			}
		}
	}
	return true
}

func (h *DynamicGrokBotHost) Run(ctx context.Context, poll, hbInterval time.Duration) error {
	if poll <= 0 {
		poll = DefaultGrokBotSafetyPollSec
	}
	if hbInterval <= 0 {
		hbInterval = DefaultGrokBotHeartbeatSec
	}
	if err := h.Register(ctx); err != nil {
		return err
	}
	h.SeedActiveBot(ctx)
	runCtx, cancel := context.WithCancel(ctx)
	streamFn := h.streamEventsFn
	if streamFn == nil {
		streamFn = h.Hub.StreamEvents
	}
	sse := newSSESupervisor(streamFn, h.sseMinBackoff, h.sseMaxBackoff)
	var bgWG sync.WaitGroup
	sseErr := make(chan error, 1)
	bgWG.Add(1)
	go func() {
		defer bgWG.Done()
		err := sse.Run(runCtx, h.PeerID, h.handleEvent, cancel)
		if err != nil && !errors.Is(err, context.Canceled) {
			select {
			case sseErr <- err:
			default:
			}
		}
	}()
	defer func() {
		if id := h.PeerID(); id != "" {
			_, _ = h.Hub.Unregister(context.Background(), id)
		}
		if h.Driver != nil {
			h.Driver.Close()
		}
	}()
	followInterval := h.followupInterval
	if followInterval <= 0 {
		followInterval = DefaultGrokBotFollowupPollSec
	}
	followStable := h.followupStable
	if followStable <= 0 {
		followStable = 2200 * time.Millisecond
	}
	pollTicker := time.NewTicker(poll)
	hbTicker := time.NewTicker(hbInterval)
	followTicker := time.NewTicker(followInterval)
	defer pollTicker.Stop()
	defer hbTicker.Stop()
	defer followTicker.Stop()
	heartbeatErr := make(chan error, 1)
	heartbeatErrOrNil := func() error {
		select {
		case err := <-heartbeatErr:
			return err
		default:
			return nil
		}
	}
	hbWakeCh := make(chan struct{}, 1)
	sysWakeCh := make(chan time.Duration, 1)
	var heartbeatWG sync.WaitGroup
	heartbeatWG.Add(1)
	go func() {
		defer heartbeatWG.Done()
		runHeartbeat := func() bool {
			prevPeerID := h.PeerID()
			if err := h.Heartbeat(runCtx); err != nil && runCtx.Err() == nil {
				if hub.IsHTTPStatus(err, 410) {
					select {
					case heartbeatErr <- err:
					default:
					}
					cancel()
					return false
				}
				h.log("heartbeat error: " + err.Error())
			}
			if h.PeerID() != prevPeerID {
				sse.ResetForWake()
			}
			return true
		}
		for {
			select {
			case <-runCtx.Done():
				return
			case <-hbWakeCh:
				if !runHeartbeat() {
					return
				}
				hbTicker.Reset(hbInterval)
			case <-hbTicker.C:
				if !runHeartbeat() {
					return
				}
			}
		}
	}()
	ww := NewWakeWatch(h.WakeCheckInterval, h.WakeJumpThreshold, h.nowFn, h.monoFn)
	bgWG.Add(1)
	go func() {
		defer bgWG.Done()
		ww.Run(runCtx, func(jump time.Duration) {
			h.log(formatWakeLog(jump))
			sse.ResetForWake()
			select {
			case hbWakeCh <- struct{}{}:
			default:
			}
			select {
			case sysWakeCh <- jump:
			default:
			}
			if h.OnWake != nil {
				h.OnWake(jump)
			}
		})
	}()
	defer func() {
		cancel()
		h.Interrupt("shutdown")
		h.mu.RLock()
		disp := h.dispatcher
		h.mu.RUnlock()
		if disp != nil {
			disp.Wait()
		}
		heartbeatWG.Wait()
		bgWG.Wait()
	}()
	if _, err := h.PollOnce(runCtx); err != nil && runCtx.Err() == nil {
		h.log("initial grokbot poll error: " + err.Error())
	}
	for {
		if runCtx.Err() != nil {
			if err := heartbeatErrOrNil(); err != nil {
				return err
			}
			return nil
		}
		select {
		case <-runCtx.Done():
			if err := heartbeatErrOrNil(); err != nil {
				return err
			}
			return nil
		case err := <-heartbeatErr:
			return err
		case err := <-sseErr:
			if hub.IsHTTPStatus(err, 410) || strings.Contains(err.Error(), "410") {
				return err
			}
		case <-sysWakeCh:
			if _, err := h.PollOnce(runCtx); err != nil && runCtx.Err() == nil {
				h.log("wake poll error: " + err.Error())
			}
			pollTicker.Reset(poll)
		case <-h.wakeCh:
			if _, err := h.PollOnce(runCtx); err != nil && runCtx.Err() == nil {
				h.log("wake poll error: " + err.Error())
			}
		case <-pollTicker.C:
			if _, err := h.PollOnce(runCtx); err != nil && runCtx.Err() == nil {
				h.log("poll error: " + err.Error())
			}
		case <-followTicker.C:
			h.PollFollowups(runCtx, followStable)
		}
	}
}

func RunDynamicGrokBotHost(ctx context.Context, base *hub.Client, driver GrokBotDriver, poll, hbInterval time.Duration, hooks HostHooks) error {
	if base == nil {
		return errors.New("hub client is required")
	}
	hostClient := base.Clone()
	hostClient.Kind = "openbot-host"
	hostClient.Role = "grokbot"
	hostClient.PID = 0
	host := NewDynamicGrokBotHost(hostClient, driver, hostClient.Name)
	host.Activity = hooks.Activity
	host.Async = hooks.Async
	host.UpdateRequest = hooks.UpdateRequest
	host.UpdateRequestWithClient = hooks.UpdateRequestWithClient
	return host.Run(ctx, poll, hbInterval)
}
