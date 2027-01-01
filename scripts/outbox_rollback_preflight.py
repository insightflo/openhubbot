#!/usr/bin/env python3
"""Rollback-compatibility preflight and seal/unseal fence for PR #527 bot outbox states.

Older pre-#527 brokers query `messages WHERE delivered = 0` without checking
`delivery_state`. If a database has `delivered = 0` rows in non-active states
(`dismissed`, `quarantined_expired`, `quarantined_overflow`), directly starting
an older broker would re-deliver cancelled or quarantined messages.

Preferred rollback path:
  1. Forward-fix on #527+, OR
  2. Run a compatibility broker that honors `delivery_state`.

Emergency legacy-downgrade workflow (when reverting to a pre-#527 binary is unavoidable):
  1. Stop the #527+ broker.
  2. Run `check` (read-only) to inspect unsealed non-active rows (exits 0 if safe, 2 if unsealed rows exist).
  3. Run `seal` to atomically record `(message_id, original_delivery_state)` into
     `outbox_rollback_fence` and set `delivered = 1` ONLY for those fenced rows.
  4. Run the legacy broker safely (active pending messages remain `delivered = 0`).
  5. When returning to #527+, stop the legacy broker, run `unseal` to atomically restore
     exact `delivered = 0` and `delivery_state = original_delivery_state` from
     `outbox_rollback_fence` (leaving post-seal messages untouched), then start #527+.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

NON_ACTIVE_STATES = ("dismissed", "quarantined_expired", "quarantined_overflow")
NON_ACTIVE_STATES_SET = frozenset(NON_ACTIVE_STATES)
RECOMMENDED_PATH = "forward_fix_or_delivery_state_compat_broker"

FENCE_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS outbox_rollback_fence (
  message_id INTEGER PRIMARY KEY,
  original_delivery_state TEXT NOT NULL,
  sealed_at TEXT NOT NULL,
  reason TEXT NOT NULL
)
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _empty_breakdown() -> dict[str, int]:
    return {
        "dismissed": 0,
        "quarantined_expired": 0,
        "quarantined_overflow": 0,
    }


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.resolve()
    uri = f"file:{urllib.parse.quote(str(resolved))}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _open_readwrite(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _has_column(conn: sqlite3.Connection, table_name: str, col_name: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return any(str(r["name"]) == col_name for r in rows)


def _read_counts(conn: sqlite3.Connection) -> tuple[dict[str, int], dict[str, int]]:
    by_state = _empty_breakdown()
    if _table_exists(conn, "messages") and _has_column(conn, "messages", "delivery_state"):
        rows = conn.execute(
            """SELECT delivery_state AS state, COUNT(*) AS n
               FROM messages
               WHERE delivered = 0
                 AND COALESCE(delivery_state, '') IN ('dismissed', 'quarantined_expired', 'quarantined_overflow')
               GROUP BY delivery_state""",
        ).fetchall()
        for r in rows:
            state = str(r["state"])
            if state in by_state:
                by_state[state] = int(r["n"])

    sealed_by_state = _empty_breakdown()
    if _table_exists(conn, "outbox_rollback_fence"):
        rows = conn.execute(
            """SELECT original_delivery_state AS state, COUNT(*) AS n
               FROM outbox_rollback_fence
               GROUP BY original_delivery_state""",
        ).fetchall()
        for r in rows:
            state = str(r["state"])
            if state in sealed_by_state:
                sealed_by_state[state] = int(r["n"])

    return by_state, sealed_by_state


def run_check(db_path: Path) -> tuple[int, dict[str, object]]:
    with _open_readonly(db_path) as conn:
        by_state, sealed_by_state = _read_counts(conn)

    unsealed_total = sum(by_state.values())
    sealed_total = sum(sealed_by_state.values())
    legacy_safe = unsealed_total == 0
    payload: dict[str, object] = {
        "ok": True,
        "command": "check",
        "db": str(db_path),
        "legacy_rollback_safe": legacy_safe,
        "unsealed_non_active_count": unsealed_total,
        "by_state": by_state,
        "sealed_count": sealed_total,
        "sealed_by_state": sealed_by_state,
        "recommended_path": RECOMMENDED_PATH,
    }
    return (0 if legacy_safe else 2), payload


def run_seal(db_path: Path, reason: str) -> tuple[int, dict[str, object]]:
    sealed_at = _utc_now_iso()
    clean_reason = (reason or "").strip() or "legacy_broker_rollback"
    sealed_now_by_state = _empty_breakdown()
    sealed_now_ids: list[int] = []

    conn = _open_readwrite(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(FENCE_TABLE_DDL)

        if _table_exists(conn, "messages") and _has_column(conn, "messages", "delivery_state"):
            candidates = conn.execute(
                """SELECT id, delivery_state
                   FROM messages
                   WHERE delivered = 0
                     AND COALESCE(delivery_state, '') IN ('dismissed', 'quarantined_expired', 'quarantined_overflow')
                   ORDER BY id ASC""",
            ).fetchall()

            fence_rows: list[tuple[int, str, str, str]] = []
            update_rows: list[tuple[int]] = []
            for row in candidates:
                msg_id = int(row["id"])
                state = str(row["delivery_state"])
                if state not in NON_ACTIVE_STATES_SET:
                    raise RuntimeError(f"unexpected delivery_state {state!r} for message {msg_id}")
                fence_rows.append((msg_id, state, sealed_at, clean_reason))
                update_rows.append((msg_id,))
                sealed_now_by_state[state] += 1
                sealed_now_ids.append(msg_id)

            if fence_rows:
                conn.executemany(
                    """INSERT INTO outbox_rollback_fence
                         (message_id, original_delivery_state, sealed_at, reason)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(message_id) DO UPDATE SET
                         original_delivery_state = excluded.original_delivery_state,
                         sealed_at = excluded.sealed_at,
                         reason = excluded.reason""",
                    fence_rows,
                )
                conn.executemany(
                    """UPDATE messages
                       SET delivered = 1
                       WHERE id = ?
                         AND delivered = 0
                         AND COALESCE(delivery_state, '') IN ('dismissed', 'quarantined_expired', 'quarantined_overflow')""",
                    update_rows,
                )

        by_state, sealed_by_state = _read_counts(conn)
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    unsealed_total = sum(by_state.values())
    sealed_total = sum(sealed_by_state.values())
    payload: dict[str, object] = {
        "ok": True,
        "command": "seal",
        "db": str(db_path),
        "sealed_now": len(sealed_now_ids),
        "sealed_now_by_state": sealed_now_by_state,
        "sealed_ids": sealed_now_ids,
        "sealed_count": sealed_total,
        "sealed_by_state": sealed_by_state,
        "unsealed_non_active_count": unsealed_total,
        "legacy_rollback_safe": unsealed_total == 0,
        "recommended_path": RECOMMENDED_PATH,
    }
    return 0, payload


def run_unseal(db_path: Path) -> tuple[int, dict[str, object]]:
    restored_by_state = _empty_breakdown()
    restored_ids: list[int] = []
    missing_message_ids: list[int] = []

    conn = _open_readwrite(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        if _table_exists(conn, "outbox_rollback_fence"):
            if not (_table_exists(conn, "messages") and _has_column(conn, "messages", "delivery_state")):
                raise RuntimeError("messages.delivery_state column is required before unsealing")

            fence_rows = conn.execute(
                """SELECT message_id, original_delivery_state
                   FROM outbox_rollback_fence
                   ORDER BY message_id ASC""",
            ).fetchall()

            for row in fence_rows:
                msg_id = int(row["message_id"])
                orig_state = str(row["original_delivery_state"])
                if orig_state not in NON_ACTIVE_STATES_SET:
                    raise RuntimeError(
                        f"corrupted outbox_rollback_fence state {orig_state!r} for message {msg_id}",
                    )
                cur = conn.execute(
                    "UPDATE messages SET delivered = 0, delivery_state = ? WHERE id = ?",
                    (orig_state, msg_id),
                )
                if cur.rowcount > 0:
                    restored_by_state[orig_state] += 1
                    restored_ids.append(msg_id)
                else:
                    missing_message_ids.append(msg_id)
                conn.execute(
                    "DELETE FROM outbox_rollback_fence WHERE message_id = ?",
                    (msg_id,),
                )

        by_state, sealed_by_state = _read_counts(conn)
        conn.execute("COMMIT")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    unsealed_total = sum(by_state.values())
    sealed_total = sum(sealed_by_state.values())
    payload: dict[str, object] = {
        "ok": True,
        "command": "unseal",
        "db": str(db_path),
        "unsealed_now": len(restored_ids),
        "unsealed_now_by_state": restored_by_state,
        "unsealed_ids": restored_ids,
        "missing_message_ids": missing_message_ids,
        "remaining_sealed_count": sealed_total,
        "unsealed_non_active_count": unsealed_total,
        "by_state": by_state,
        "legacy_rollback_safe": unsealed_total == 0,
        "recommended_path": RECOMMENDED_PATH,
    }
    return 0, payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Rollback-compatibility preflight and seal/unseal fence for PR #527 bot outbox states.",
    )
    parser.add_argument(
        "--db",
        type=Path,
        required=True,
        help="Path to the broker SQLite database file.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser(
        "check",
        help="Read-only preflight: exit 0 if legacy_rollback_safe, exit 2 if unsealed dismissed/quarantined rows exist.",
    )
    p_seal = sub.add_parser(
        "seal",
        help="Atomically fence dismissed/quarantined rows (delivered=1) for emergency downgrade to a pre-#527 broker.",
    )
    p_seal.add_argument(
        "--reason",
        default="legacy_broker_rollback",
        help="Audit reason recorded in outbox_rollback_fence (default: legacy_broker_rollback).",
    )
    sub.add_parser(
        "unseal",
        help="Atomically restore exact delivered=0 and original delivery_state from outbox_rollback_fence on return to #527+.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path: Path = args.db

    if not db_path.exists():
        print(
            json.dumps(
                {
                    "ok": False,
                    "command": args.command,
                    "error": f"database file not found: {db_path}",
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    try:
        if args.command == "check":
            rc, payload = run_check(db_path)
        elif args.command == "seal":
            rc, payload = run_seal(db_path, reason=args.reason)
        elif args.command == "unseal":
            rc, payload = run_unseal(db_path)
        else:
            parser.error(f"unknown command: {args.command}")
            return 1
    except Exception as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "command": args.command,
                    "db": str(db_path),
                    "error": str(exc),
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 1

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
