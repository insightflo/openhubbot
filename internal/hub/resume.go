package hub

import (
	"strings"

	"github.com/insightflo/peers-bridge/internal/config"
)

// A temporary bot (kind "peer") is removed from the hub when it stops. The hub
// gives it a resume key, and the same bot started again sends that key back to
// return with the same id, chat room, tasks, and schedules.
//
// The ticket is kept in state.json (0600) per hub and bot name, so bots that
// share a state directory never pick up each other's identity.

const resumeStateKey = "resume"

type resumeTicket struct{ PeerID, Key string }

func (c *Client) resumeSlot() string {
	return strings.TrimRight(c.BaseURL, "/") + " " + strings.ToLower(strings.TrimSpace(c.Name))
}

func (c *Client) isTemporaryPeer() bool { return c.Kind == "" || c.Kind == "peer" }

func (c *Client) loadResumeTicket() resumeTicket {
	slots, _ := c.loadState()[resumeStateKey].(map[string]any)
	slot, _ := slots[c.resumeSlot()].(map[string]any)
	id, _ := slot["peer_id"].(string)
	key, _ := slot["key"].(string)
	return resumeTicket{PeerID: id, Key: key}
}

func (c *Client) saveResumeTicket(id, key string) error {
	c.stateMu.Lock()
	defer c.stateMu.Unlock()
	st := c.loadState()
	slots, _ := st[resumeStateKey].(map[string]any)
	if slots == nil {
		slots = map[string]any{}
	}
	slots[c.resumeSlot()] = map[string]any{"peer_id": id, "key": key}
	st[resumeStateKey] = slots
	return config.WriteJSONAtomic(c.statePath(), st, 0600)
}

// addResumeTicket asks for a resume key and presents the saved one, if any.
func (c *Client) addResumeTicket(payload map[string]any) bool {
	if !c.isTemporaryPeer() {
		return false
	}
	payload["resumable"] = true
	if t := c.loadResumeTicket(); t.PeerID != "" && t.Key != "" {
		payload["resume_peer_id"] = t.PeerID
		payload["resume_key"] = t.Key
	}
	return true
}
