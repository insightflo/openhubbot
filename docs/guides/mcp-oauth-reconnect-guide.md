# MCP OAuth Reconnect Guide (PR #506 legacy fail-closed rows)

Audience: hub operators upgrading a peers-bridge/OpenHubBot deployment that
already issued MCP OAuth tokens **before** PR #506 (`feat/g2-pr-a-oauth-hardening`
+ `fix/mcp-oauth): PR #506`). After the upgrade, a small legacy subset of OAuth
rows is fail-closed revoked and needs a **one-time re-approval**. Everything
else — including every non-OAuth credential — keeps working untouched.

## 1. Who is affected (and who is NOT)

### Affected: legacy OAuth rows with no immutable peer binding

PR #506 added the immutable `peer_id` binding to `mcp_oauth_codes` and
`mcp_oauth_tokens` (resolved exactly once at approval, never re-derived from an
alias). Rows minted before that column existed carry `peer_id IS NULL` (or `''`).
On the first startup after the upgrade, the idempotent migration:

- **revokes every `mcp_oauth_tokens` row with `peer_id IS NULL`/`''`**
  (`revoked_at` is set; an existing revocation timestamp is preserved), and
- **consumes every unused `mcp_oauth_codes` row with `peer_id IS NULL`/`''`**
  (`used_at` is set), so it can never be exchanged later.

Why fail-closed instead of an alias backfill: an alias string alone cannot prove
the current peer is the peer the operator originally approved (aliases can be
deleted and re-registered by anyone), so a same-alias peer created after a delete
could silently inherit the old token. These rows therefore require a fresh OAuth
approval — there is NO alias fallback, ever:

- `/mcp` with a legacy access token → **`401 invalid_token`**
  ("The OAuth token has no bound peer; re-approve the connection").
- `/oauth/token` refresh with a legacy refresh token → `invalid_grant`.
- `/oauth/token` exchange of a legacy unused code → `invalid_grant`.

OAuth rows that already carry a `peer_id` (approved on or after PR #506) are
**NOT** revoked and keep working across the upgrade, restarts, and peer renames
(the binding is the immutable peer id, not the alias).

### NOT affected: every non-OAuth credential (100% untouched)

| Credential | Used by | Effect of the PR #506 upgrade |
| --- | --- | --- |
| **Static `HUB_TOKEN` Bearer** (`CLAUDE_PEERS_HUB_TOKEN`) | dashboard login, Go `peers` CLI legacy mode, service bridges, HubBot (`services/hubbot-rust`), operator APIs | **None.** The migration only touches `mcp_oauth_tokens` / `mcp_oauth_codes`. |
| **Per-peer `ohb_pt_*` tokens** (`peer_api_tokens`) | CLI peers (`peers connect --use-peer-token`), Server peers, Herdr workers, OpenBot hosts/children, HTTP #499 pairing peers (`pairing-bootstrap` label) | **None.** Separate table, separate revocation paths; not read by the OAuth migration. |
| **Pairing bootstrap codes** (`pairing_bootstrap_codes`) | HTTP #499 `POST /api/pairing/claim` | **None.** |
| **Dashboard `ohb_sse` session cookies** | web dashboard / operator console | **None.** (They can be used to re-approve OAuth — see below.) |

## 2. Exact revocation scope of each path

| Path | Scope | Trigger |
| --- | --- | --- |
| `revokeAllForPeer(peerId)` | Every active token across **all families** bound to `peer_id` + marks every unused (`used_at IS NULL`) auth code bound to the peer as used. Already-used codes stay dead via single-use `used_at` + TTL on `/oauth/token`. | `deletePeerCascade` (peer deletion), operator `POST /api/mcp/oauth/peers/:id/revoke`. |
| `revokeFamilyForOperator(familyId)` | Every active token in **one family** (regardless of which peer(s) it is bound to). | Operator `POST /api/mcp/oauth/families/:id/revoke` (dashboard sessions panel). |
| RFC 7009 `POST /oauth/revoke` | The **presented** token only; presenting a refresh token revokes its whole family. Possession of the bearer token itself is sufficient (public-client case). | The MCP client itself (token lifecycle), per RFC 7009. |
| PR #506 legacy migration | One-time, startup: all `peer_id IS NULL`/`''` rows as described above. | First boot after upgrading a pre-#506 database. |

## 3. Pre-deploy check (operator)

On the hub host, before upgrading, inspect the SQLite database
(`CLAUDE_PEERS_DB`, default `peers.db`):

```sh
sqlite3 peers.db "SELECT COUNT(*) FROM mcp_oauth_tokens WHERE peer_id IS NULL OR peer_id = '';"
sqlite3 peers.db "SELECT COUNT(*) FROM mcp_oauth_codes  WHERE used_at IS NULL AND (peer_id IS NULL OR peer_id = '');"
sqlite3 peers.db "SELECT alias, client_id, created_at FROM mcp_oauth_tokens WHERE peer_id IS NULL OR peer_id = '' GROUP BY alias;"
```

- **0 / 0** → nothing to do; the upgrade revokes zero rows and no re-approvals
  are needed.
- **> 0** → the listed bot aliases will need one re-approval each after the
  upgrade. Tell those bot owners before upgrading so the `401 invalid_token`
  on their next `/mcp` call is expected, not a mystery.

(The migration is idempotent: it uses `COALESCE` to keep the original
revocation timestamp, so re-running it or double-initializing is safe.)

## 4. Reconnect steps (one-time re-approval)

No hub-side secret rotation is required. The re-approval happens through the
same web dashboard session the operator already uses:

1. **Let the MCP client start the flow.** The bot's MCP client (e.g. Claude)
   calls `/mcp`, receives `401` + `WWW-Authenticate`, and follows OAuth
   discovery (`/.well-known/oauth-protected-resource` → authorization server
   metadata). Registered OAuth clients survive the upgrade, so the client
   usually reuses its `client_id`; otherwise it re-registers at `/register`.
2. **Open the approval page** the client navigated to
   (`GET /oauth/authorize?...`). Sign in with your **web dashboard session**
   (the same hub login you use for the dashboard) — an api-scoped
   `ohb_sse` operator cookie or a verified Cloudflare Access identity is
   enough for a one-click approval; the raw hub token form also still works.
3. **Enter the bot name** (`bot_name`) exactly as the peer should be bound
   (usually the pre-existing peer alias). If the peer still exists, the fresh
   token re-binds to that SAME immutable peer id — rooms, history, and
   schedules are preserved. If the peer was deleted, a new peer is created.
4. **Approve.** The client receives the redirect code and exchanges it at
   `/oauth/token` — the new rows carry the immutable `peer_id` binding and are
   not affected by the legacy migration again.
5. **Verify**: the bot's next `/mcp` call (e.g. `tools/list`) returns `200`,
   and `GET /api/mcp/oauth/sessions` (operator) shows the family with a
   non-null `peer_id`.

### If the bot keeps failing after re-approval

- `401 invalid_token: "The OAuth token's bound peer is no longer available"`
  → the bound peer was deleted (or became human/`hubbot`/`dashboard`/host).
  OAuth tokens can never bind to those; re-create a normal bot peer and
  re-approve.
- Check for leftover revoked families in the dashboard sessions panel
  (`GET /api/mcp/oauth/sessions`) and clean up with the family/peer revoke
  buttons if you want the list tidy — revocation of an already-dead row is
  harmless.

## 5. Zero-effect confirmation checklist (post-deploy)

- Static `HUB_TOKEN` Bearer: `curl -H "Authorization: Bearer $HUB_TOKEN" .../health` → 200.
- A CLI/Server/Herdr/OpenBot peer token (`ohb_pt_...`): `POST /poll-messages`
  with that Bearer → 200 (unchanged).
- An HTTP #499 pairing peer: `POST /api/pairing/poll` with the pairing
  `broker_auth` → 200 (unchanged).
- Only OAuth bots listed in the pre-deploy check needed the one re-approval.
