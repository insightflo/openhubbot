package hub

// Opt-in per-peer token mode for `peers connect --use-peer-token`
// (env PEERS_USE_PEER_TOKEN=1).
//
// Flow: the client registers with the master hub token and asks the hub for
// `issue_peer_token: true`. The hub answers with a fresh `ohb_pt_` token bound
// to this peer (and revokes the previous auto-issued one), the client stores it
// in its own state.json (0600, same file as peer_id) and swaps c.Auth to it, so
// everything after registration — SSE, polling, heartbeats — runs on the peer
// token. A plain 401 on the peer token (unknown to the hub, e.g. its DB was
// reset, or the peer was deleted) clears the saved token, falls back to the hub
// token and asks for a fresh one on the next registration.
//
// Operator revocation is different: the hub answers 401
// `{"error":"peer_token_revoked"}` and the client returns ErrPeerTokenRevoked
// WITHOUT falling back to the hub token or re-issuing, otherwise revoking a
// bot's token would be undone by the bot within one request. The daemon stops;
// only `peers connect --reissue-peer-token` clears the saved token and asks for
// a new one.
//
// The token is never written to ~/.peers-bridge/hub.env and never exported to
// child processes: it lives in state.json and in this struct only. Clone()
// hands out the hub token, never the peer token, so host / child clients keep
// registering with the hub token as before.

import (
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/insightflo/peers-bridge/internal/config"
)

// PeerTokenPrefix is the prefix of every hub-issued per-peer token.
const PeerTokenPrefix = "ohb_pt_"

const (
	stateKeyPeerToken      = "peer_token"
	stateKeyPeerTokenAlias = "peer_token_alias"
)

// PeerTokenRevokedCode is the hub's 401 error code for an operator-revoked
// peer token.
const PeerTokenRevokedCode = "peer_token_revoked"

// ErrPeerTokenRevoked is returned (wrapped around the *HTTPError) when the hub
// reports that the operator revoked this client's peer token. Callers must
// stop: no hub-token fallback, no automatic re-issue.
var ErrPeerTokenRevoked = errors.New("operator revoked this bot's peer token")

// PeerTokenRevokedStopMessage is what a daemon logs when it stops on
// ErrPeerTokenRevoked.
const PeerTokenRevokedStopMessage = "operator revoked this bot's peer token; not auto-reissuing. Run 'peers connect --reissue-peer-token' to reconnect."

// isPeerTokenRevokedResponse reports whether a 401 body carries the hub's
// peer_token_revoked code. Any other 401 (unknown token, generic
// "unauthorized") is not a revocation.
func isPeerTokenRevokedResponse(status int, body []byte) bool {
	if status != 401 || len(body) == 0 {
		return false
	}
	var payload struct {
		Error string `json:"error"`
	}
	return json.Unmarshal(body, &payload) == nil && payload.Error == PeerTokenRevokedCode
}

// peerTokenRevokedError marks the client as revoked and returns an error that
// matches both ErrPeerTokenRevoked and the underlying *HTTPError (401).
func (c *Client) peerTokenRevokedError(he *HTTPError) error {
	c.mu.Lock()
	c.peerTokenRevoked = true
	c.peerTokenPending = false
	c.mu.Unlock()
	c.peerTokenLog(PeerTokenRevokedStopMessage)
	return fmt.Errorf("%w: %w", ErrPeerTokenRevoked, he)
}

// PeerTokenRevoked reports whether the hub has told this client that its peer
// token was revoked by the operator. It stays true for the client's lifetime.
func (c *Client) PeerTokenRevoked() bool {
	if c == nil {
		return false
	}
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.peerTokenRevoked
}

// Peer token modes reported by EnablePeerToken.
const (
	PeerTokenModeActive  = "peer-token" // a peer token is already in use
	PeerTokenModeIssue   = "issue"      // next registration asks the hub for one
	PeerTokenModeNoToken = "no-auth"    // nothing to register with: unchanged
)

func bareToken(auth string) string {
	v := strings.TrimSpace(auth)
	if strings.HasPrefix(strings.ToLower(v), "bearer ") {
		v = strings.TrimSpace(v[7:])
	}
	return v
}

// IsPeerToken reports whether auth (raw or "Bearer ...") is a per-peer token.
func IsPeerToken(auth string) bool {
	return strings.HasPrefix(bareToken(auth), PeerTokenPrefix)
}

// authValue returns the Authorization value currently in use.
func (c *Client) authValue() string {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return c.Auth
}

// masterAuth is the credential handed to clones: the hub token when this
// client swapped to a peer token, otherwise whatever it was configured with.
func (c *Client) masterAuth() string {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if c.usePeerToken && c.hubAuth != "" {
		return c.hubAuth
	}
	return c.Auth
}

// LoadPeerToken returns the peer token saved in state.json for this client's
// name, or "" when none is saved (or it was saved under a different alias,
// matching how loadPeerID ignores a peer_id saved for another alias).
func (c *Client) LoadPeerToken() string {
	st := c.loadState()
	tok, _ := st[stateKeyPeerToken].(string)
	tok = strings.TrimSpace(tok)
	if !IsPeerToken(tok) {
		return ""
	}
	alias, _ := st[stateKeyPeerTokenAlias].(string)
	if strings.TrimSpace(alias) != "" && strings.TrimSpace(c.Name) != "" && !strings.EqualFold(strings.TrimSpace(alias), strings.TrimSpace(c.Name)) {
		return ""
	}
	return tok
}

// SavePeerToken stores token in state.json (0600) beside peer_id.
func (c *Client) SavePeerToken(token string) error {
	c.stateMu.Lock()
	defer c.stateMu.Unlock()
	st := c.loadState()
	st[stateKeyPeerToken] = bareToken(token)
	st[stateKeyPeerTokenAlias] = c.Name
	st["updated_at"] = time.Now().UTC().Format(time.RFC3339)
	return config.WriteJSONAtomic(c.statePath(), st, 0600)
}

// ClearPeerToken removes the saved peer token from state.json.
func (c *Client) ClearPeerToken() error { return c.clearPeerTokenIf("") }

// clearPeerTokenIf removes the saved token; with a non-empty rejected token it
// only does so when the saved one is that token, so a newer token saved by a
// concurrent registration is not thrown away.
func (c *Client) clearPeerTokenIf(rejected string) error {
	c.stateMu.Lock()
	defer c.stateMu.Unlock()
	st := c.loadState()
	saved, ok := st[stateKeyPeerToken].(string)
	if !ok {
		return nil
	}
	if rejected != "" && bareToken(saved) != bareToken(rejected) {
		return nil
	}
	delete(st, stateKeyPeerToken)
	delete(st, stateKeyPeerTokenAlias)
	st["updated_at"] = time.Now().UTC().Format(time.RFC3339)
	return config.WriteJSONAtomic(c.statePath(), st, 0600)
}

// EnablePeerToken turns on per-peer token mode. A saved token is put in use at
// once; otherwise the next Register asks the hub for one. Call it before the
// daemon registers so the SSE stream starts on the peer token.
func (c *Client) EnablePeerToken() string {
	c.mu.Lock()
	current := c.Auth
	c.usePeerToken = true
	if IsPeerToken(current) {
		// Configured with a peer token directly: nothing to issue or fall back to.
		c.mu.Unlock()
		return PeerTokenModeActive
	}
	c.hubAuth = current
	c.mu.Unlock()
	if tok := c.LoadPeerToken(); tok != "" {
		c.mu.Lock()
		c.Auth = config.NormalizeAuth(tok)
		c.mu.Unlock()
		return PeerTokenModeActive
	}
	if strings.TrimSpace(current) == "" {
		return PeerTokenModeNoToken
	}
	c.mu.Lock()
	c.peerTokenPending = true
	c.mu.Unlock()
	return PeerTokenModeIssue
}

// UsingPeerToken reports whether requests currently carry a per-peer token.
func (c *Client) UsingPeerToken() bool { return IsPeerToken(c.authValue()) }

// PeerTokenReissueNeeded reports whether peer-token mode is on but the client
// is running on the hub token and should register again to get a peer token
// (first start without a saved token, or after a 401 fallback).
func (c *Client) PeerTokenReissueNeeded() bool {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return !c.peerTokenRevoked && c.usePeerToken && c.peerTokenPending && c.hubAuth != "" && c.Auth == c.hubAuth
}

// peerTokenIssuable reports whether a registration right now should ask the
// hub for a peer token: only while authenticating with the hub token.
func (c *Client) peerTokenIssuable() bool {
	c.mu.RLock()
	defer c.mu.RUnlock()
	return !c.peerTokenRevoked && c.usePeerToken && c.hubAuth != "" && c.Auth == c.hubAuth
}

// adoptIssuedPeerToken saves and starts using a token returned by /register.
func (c *Client) adoptIssuedPeerToken(token string) {
	c.mu.Lock()
	c.peerTokenPending = false
	c.mu.Unlock()
	token = bareToken(token)
	if !IsPeerToken(token) {
		c.peerTokenLog("hub did not issue a peer token; staying on the hub token")
		return
	}
	if err := c.SavePeerToken(token); err != nil {
		c.peerTokenLog("peer token: could not save to state.json: " + err.Error())
	}
	c.mu.Lock()
	c.Auth = config.NormalizeAuth(token)
	c.mu.Unlock()
	c.peerTokenLog("hub_auth: peer-token (issued and saved to state.json; the hub token is only kept in memory as a fallback)")
}

// fallbackFromPeerToken handles a plain (not peer_token_revoked) 401 for a
// request sent with `used`. When
// that was the active peer token and a hub token is available, it clears the
// saved token, switches back to the hub token and marks a re-issue as
// pending. It returns true when the request should be retried with the
// current credential.
func (c *Client) fallbackFromPeerToken(used string) bool {
	c.mu.Lock()
	if c.peerTokenRevoked || !c.usePeerToken || c.hubAuth == "" || !IsPeerToken(used) {
		c.mu.Unlock()
		return false
	}
	if c.Auth != used {
		// Another goroutine already switched credentials: retry with those.
		retry := c.Auth != ""
		c.mu.Unlock()
		return retry
	}
	c.Auth = c.hubAuth
	c.peerTokenPending = true
	c.mu.Unlock()
	_ = c.clearPeerTokenIf(used)
	c.peerTokenLog("peer token rejected (401); cleared it from state.json and fell back to the hub token")
	return true
}

func (c *Client) peerTokenLog(msg string) {
	c.mu.RLock()
	logf := c.PeerTokenLogger
	c.mu.RUnlock()
	if logf != nil {
		logf(msg)
	}
}
