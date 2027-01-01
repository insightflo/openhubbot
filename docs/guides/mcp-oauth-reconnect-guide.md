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

## 3. Pre-deploy check (operator, strictly read-only)

Before upgrading, inspect the SQLite database (`CLAUDE_PEERS_DB`, default
`peers.db`) in **read-only mode** using the schema-introspecting script below.

> **Why not run raw `WHERE peer_id IS NULL` directly?**
> - **Pre-#506 databases do not have a `peer_id` column yet** on
>   `mcp_oauth_tokens` or `mcp_oauth_codes`, so a direct query with
>   `WHERE peer_id IS NULL` crashes with `no such column: peer_id`.
> - **Counting all rows in `mcp_oauth_tokens` massively overcounts real
>   reconnect targets**: rotating refresh tokens leave behind historical rows
>   (`used_at IS NOT NULL`, `revoked_at IS NOT NULL`, or `expires_at <= now_ms`),
>   so a single live connector family can have dozens of dead rows. All
>   timestamps in `mcp_oauth_tokens` and `mcp_oauth_codes` are **epoch
>   milliseconds (`INTEGER`)**, matching `Date.now()` in `broker/mcp_oauth.ts`.

The script below:
- opens SQLite strictly **read-only** (`file:<path>?mode=ro`, `uri=True`, plus
  `PRAGMA query_only = ON`),
- checks `sqlite_master` first so hubs that have never initialized OAuth tables
  report `0 / not_initialized` cleanly with no error,
- inspects `PRAGMA table_info(...)` for `peer_id` (and `alias`, `kind`,
  `family_expires_at`):
  - **Pre-#506 schema (`pre_506_no_peer_id_column`)**: omits the `peer_id`
    predicate and classifies every active row as `legacy_unbound`.
  - **Post-#506 schema (`post_506_with_peer_id_column`)**: splits active rows
    into `legacy_unbound` (`peer_id IS NULL OR TRIM(peer_id) = ''`) vs `bound`
    (`peer_id IS NOT NULL AND TRIM(peer_id) != ''`),
- filters active live tokens with
  `revoked_at IS NULL AND used_at IS NULL AND expires_at > now_ms` (and
  `family_expires_at IS NULL OR family_expires_at > now_ms` when that column
  exists) and active authorization codes with
  `used_at IS NULL AND expires_at > now_ms`,
- reports **aggregate counts only** (no raw tokens, hashes, client secrets,
  peer IDs, or aliases).

```sh
python3 - "${CLAUDE_PEERS_DB:-peers.db}" <<'PY'
import json
import os
import sqlite3
import sys
import time
from urllib.parse import quote

db_path = os.path.abspath(sys.argv[1])
if not os.path.exists(db_path):
    raise SystemExit(f"DB file not found: {db_path}")

now_ms = int(time.time() * 1000)
uri = f"file:{quote(db_path, safe='/')}?mode=ro"
con = sqlite3.connect(uri, uri=True)
con.execute("PRAGMA query_only = ON")
cur = con.cursor()

tables = {
    row[0]
    for row in cur.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' "
        "AND name IN ('mcp_oauth_tokens', 'mcp_oauth_codes')"
    )
}


def table_cols(table):
    return {row[1] for row in cur.execute(f"PRAGMA table_info({table})")}


def empty_token_bucket():
    return {
        "active_token_rows": 0,
        "active_access_rows": 0,
        "active_refresh_rows": 0,
        "active_families": 0,
        "active_distinct_aliases": 0,
    }


def inspect_tokens():
    if "mcp_oauth_tokens" not in tables:
        return {
            "table_present": False,
            "status": "not_initialized",
            "schema_mode": "oauth_tables_absent",
            "total_historical_rows": 0,
            "active_token_rows": 0,
            "active_families": 0,
            "active_distinct_aliases": 0,
            "legacy_unbound": empty_token_bucket(),
            "bound": empty_token_bucket(),
        }

    cols = table_cols("mcp_oauth_tokens")
    has_peer_id = "peer_id" in cols
    has_alias = "alias" in cols
    has_kind = "kind" in cols
    has_family_exp = "family_expires_at" in cols

    total_rows = cur.execute("SELECT COUNT(*) FROM mcp_oauth_tokens").fetchone()[0]
    active_where = "revoked_at IS NULL AND used_at IS NULL AND expires_at > ?"
    active_params = [now_ms]
    if has_family_exp:
        active_where += " AND (family_expires_at IS NULL OR family_expires_at > ?)"
        active_params.append(now_ms)

    alias_expr = "COUNT(DISTINCT NULLIF(TRIM(alias), ''))" if has_alias else "0"
    access_expr = "SUM(CASE WHEN kind = 'access' THEN 1 ELSE 0 END)" if has_kind else "0"
    refresh_expr = "SUM(CASE WHEN kind = 'refresh' THEN 1 ELSE 0 END)" if has_kind else "0"

    def bucket(extra_where=""):
        where = f"{active_where} AND ({extra_where})" if extra_where else active_where
        row = cur.execute(
            f"SELECT COUNT(*), COALESCE({access_expr}, 0), COALESCE({refresh_expr}, 0), "
            f"COUNT(DISTINCT family_id), {alias_expr} "
            f"FROM mcp_oauth_tokens WHERE {where}",
            active_params,
        ).fetchone()
        return {
            "active_token_rows": int(row[0] or 0),
            "active_access_rows": int(row[1] or 0),
            "active_refresh_rows": int(row[2] or 0),
            "active_families": int(row[3] or 0),
            "active_distinct_aliases": int(row[4] or 0),
        }

    if not has_peer_id:
        schema_mode = "pre_506_no_peer_id_column"
        legacy = bucket()
        bound = empty_token_bucket()
    else:
        schema_mode = "post_506_with_peer_id_column"
        legacy = bucket("peer_id IS NULL OR TRIM(peer_id) = ''")
        bound = bucket("peer_id IS NOT NULL AND TRIM(peer_id) != ''")

    overall = bucket()
    return {
        "table_present": True,
        "status": "ok",
        "schema_mode": schema_mode,
        "total_historical_rows": int(total_rows),
        "active_token_rows": overall["active_token_rows"],
        "active_families": overall["active_families"],
        "active_distinct_aliases": overall["active_distinct_aliases"],
        "legacy_unbound": legacy,
        "bound": bound,
    }


def inspect_codes():
    if "mcp_oauth_codes" not in tables:
        return {
            "table_present": False,
            "status": "not_initialized",
            "schema_mode": "oauth_tables_absent",
            "total_historical_rows": 0,
            "active_codes": 0,
            "legacy_unbound_active_codes": 0,
            "bound_active_codes": 0,
        }

    cols = table_cols("mcp_oauth_codes")
    has_peer_id = "peer_id" in cols
    total_rows = cur.execute("SELECT COUNT(*) FROM mcp_oauth_codes").fetchone()[0]
    active_where = "used_at IS NULL AND expires_at > ?"

    if not has_peer_id:
        schema_mode = "pre_506_no_peer_id_column"
        legacy_active = cur.execute(
            f"SELECT COUNT(*) FROM mcp_oauth_codes WHERE {active_where}", (now_ms,)
        ).fetchone()[0]
        bound_active = 0
    else:
        schema_mode = "post_506_with_peer_id_column"
        legacy_active = cur.execute(
            f"SELECT COUNT(*) FROM mcp_oauth_codes "
            f"WHERE {active_where} AND (peer_id IS NULL OR TRIM(peer_id) = '')",
            (now_ms,),
        ).fetchone()[0]
        bound_active = cur.execute(
            f"SELECT COUNT(*) FROM mcp_oauth_codes "
            f"WHERE {active_where} AND peer_id IS NOT NULL AND TRIM(peer_id) != ''",
            (now_ms,),
        ).fetchone()[0]

    return {
        "table_present": True,
        "status": "ok",
        "schema_mode": schema_mode,
        "total_historical_rows": int(total_rows),
        "active_codes": int(legacy_active + bound_active),
        "legacy_unbound_active_codes": int(legacy_active),
        "bound_active_codes": int(bound_active),
    }


tokens_report = inspect_tokens()
codes_report = inspect_codes()
con.close()

report = {
    "checked_at_ms": now_ms,
    "read_only": True,
    "mcp_oauth_tokens": tokens_report,
    "mcp_oauth_codes": codes_report,
    "estimated_reconnect_target_families": tokens_report["legacy_unbound"]["active_families"],
    "estimated_reconnect_target_aliases": tokens_report["legacy_unbound"]["active_distinct_aliases"],
}
print(json.dumps(report, indent=2))
PY
```

How to read the output:

- **`table_present: false` / `status: "not_initialized"`** → OAuth tables do not
  exist in this DB (`0` targets); nothing to re-approve.
- **`estimated_reconnect_target_families == 0` and
  `legacy_unbound_active_codes == 0`** → no live legacy connectors will be
  disrupted (even if `total_historical_rows > 0`, those are already rotated,
  revoked, or expired rows).
- **`estimated_reconnect_target_families > 0`** → this is an **estimate of
  live legacy token families (actual reconnect targets)**, distinct from
  `total_historical_rows`. Compare `active_families` with
  `active_distinct_aliases` to gauge how many distinct bots need one
  re-approval after the upgrade, and notify their owners beforehand so the
  `401 invalid_token` on their next `/mcp` call is expected.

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
5. **Verify (strictly read-only)**: run a non-destructive `/mcp` call —
   `tools/list`, `list_peers`, or `check_inbox` with `{"peek": true}` — and
   confirm `200`, then check `GET /api/mcp/oauth/sessions` (operator) to confirm
   the new family shows a non-null `peer_id`.
   > **Never call `check_inbox` without `"peek": true` during a verification
   > check**: `peek` defaults to `false`, which marks returned unread messages
   > as delivered before the bot actually handles them.

### If the bot keeps failing after re-approval

- `401 invalid_token: "The OAuth token's bound peer is no longer available"`
  → the bound peer was deleted (or became human/`hubbot`/`dashboard`/host).
  OAuth tokens can never bind to those; re-create a normal bot peer and
  re-approve.
- Check for leftover revoked families in the dashboard sessions panel
  (`GET /api/mcp/oauth/sessions`) and clean up with the family/peer revoke
  buttons if you want the list tidy — revocation of an already-dead row is
  harmless.

## 5. Pre/Post verification checklist (strictly read-only / non-destructive)

> **Audit safety rule — never run a delivery-marking poll during verification.**
> `POST /poll-messages` defaults to `mark_delivered: true` and MCP
> `check_inbox` defaults to `peek: false`. Running either with defaults during
> an upgrade audit or smoke test will prematurely mark real unread messages as
> delivered and can cause a bot to miss pending work. Always use read-only
> endpoints (`GET /health`, `POST /list-peers`, `GET /api/mcp/oauth/sessions`,
> MCP `tools/list` / `list_peers`) or explicitly opt out of delivery acks
> (`"mark_delivered": false` / `{"peek": true}`).

- **Static `HUB_TOKEN` Bearer (operator)**:
  - `GET /health` with `Authorization: Bearer $HUB_TOKEN` → `200`.
  - `GET /api/mcp/oauth/sessions` (operator Bearer / `ohb_sse` cookie / CF
    Access) → `200`, showing active families with non-null `peer_id` after
    re-approval (read-only; never returns raw tokens or hashes).
- **CLI / Server / Herdr / OpenBot peer token (`ohb_pt_...`)**:
  - Preferred (strictly read-only): `POST /list-peers` with that Bearer and
    body `{}` → `200` (unchanged).
  - If verifying inbox read access directly: `POST /poll-messages` **must**
    send `{"mark_delivered": false}` so unread messages are not consumed.
- **HTTP #499 pairing peer (`broker_auth`)**:
  - Preferred (strictly read-only): `POST /list-peers` with `broker_auth` and
    body `{}` → `200` (unchanged).
  - If verifying the pairing poll endpoint specifically: `POST /api/pairing/poll`
    with `{"mark_delivered": false}` (and no `ack_ids`) → `200` without marking
    messages delivered.
- **Re-approved MCP OAuth connector (`/mcp`)**:
  - Strictly read-only MCP calls: `tools/list`, `list_peers`, or
    `check_inbox` with `{"peek": true}` → `200`.
- **Post-deploy DB re-check**:
  - Re-run the §3 read-only introspection script after upgrading and
    re-approving affected connectors; confirm
    `schema_mode == "post_506_with_peer_id_column"`,
    `estimated_reconnect_target_families == 0`,
    `legacy_unbound_active_codes == 0`, and `bound.active_families` matches the
    active re-approved connectors.
