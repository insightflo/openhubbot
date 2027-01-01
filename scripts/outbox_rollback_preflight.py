#!/usr/bin/env python3
"""Rollback-compatibility preflight and seal/unseal fence for PR #527 bot outbox states.

Older pre-#527 brokers query `messages WHERE delivered = 0` without checking
`delivery_state`. If a database has `delivered = 0` rows in non-active states
(`dismissed`, `quarantined_expired`, `quarantined_overflow`), directly starting
an older broker would re-deliver cancelled or quarantined messages.

Preferred rollback path (STRONGLY PREFERRED):
  1. Forward-fix on #527+, OR
  2. Run a `delivery_state`-aware compatibility broker.

Emergency-only limitation:
  `seal` is an EMERGENCY DELIVERY-ONLY FENCE. While sealed, a downgraded
  pre-#527 legacy broker will see fenced rows as `delivered = 1` in delivery
  and unanswered statistics until `unseal` is run on return to #527+.

Emergency legacy-downgrade workflow (when reverting to a pre-#527 binary is unavoidable):
  1. Stop the #527+ broker service and take a verified SQLite backup.
  2. Run `check` (read-only) to inspect unsealed non-active rows (exits 0 if safe, 2 if unsealed rows exist).
  3. Run `seal --confirm-service-stopped-and-backed-up` to atomically record
     `(message_id, original_delivery_state, sealed_delivered=1, message_fingerprint, sealed_at, reason)`
     into `outbox_rollback_fence` and set `delivered = 1` ONLY for those fenced rows.
  4. Run the legacy broker safely (active pending messages remain `delivered = 0`).
  5. When returning to #527+, stop the legacy broker, take a verified SQLite backup,
     and run `unseal --confirm-service-stopped-and-backed-up`. `unseal` performs an
     all-or-nothing atomic CAS verification of EVERY fenced row (row existence,
     non-empty matching SHA-256 `message_fingerprint`, `delivered == sealed_delivered`,
     and `delivery_state == original_delivery_state`) before any UPDATE/DELETE;
     if ANY row fails validation, the transaction rolls back untouched and exits 3.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

NON_ACTIVE_STATES = ("dismissed", "quarantined_expired", "quarantined_overflow")
NON_ACTIVE_STATES_SET = frozenset(NON_ACTIVE_STATES)
RECOMMENDED_PATH = "forward_fix_or_delivery_state_compat_broker"
CONFIRM_FLAG = "--confirm-service-stopped-and-backed-up"
EMERGENCY_FENCE_LIMITATION = (
    "Emergency delivery-only fence: while sealed, a downgraded pre-#527 legacy broker "
    "sees fenced rows as delivered=1 in delivery/unanswered stats until unsealed on #527+. "
    "Forward-fix or a delivery_state-aware compatibility broker is strongly preferred."
)

FENCE_TABLE_DDL = """
CREATE TABLE IF NOT EXISTS outbox_rollback_fence (
  message_id INTEGER PRIMARY KEY,
  original_delivery_state TEXT NOT NULL,
  sealed_delivered INTEGER NOT NULL DEFAULT 1,
  message_fingerprint TEXT NOT NULL DEFAULT '',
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


def _compute_message_fingerprint(
    msg_id: int,
    from_id: object,
    to_id: object,
    room_id: object,
    sent_at: object,
    text: object,
) -> str:
    canonical = json.dumps(
        [
            int(msg_id),
            "" if from_id is None else str(from_id),
            "" if to_id is None else str(to_id),
            "" if room_id is None else str(room_id),
            "" if sent_at is None else str(sent_at),
            "" if text is None else str(text),
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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


def _ensure_fence_schema(conn: sqlite3.Connection) -> None:
    conn.execute(FENCE_TABLE_DDL)
    if not _has_column(conn, "outbox_rollback_fence", "sealed_delivered"):
        conn.execute(
            "ALTER TABLE outbox_rollback_fence ADD COLUMN sealed_delivered INTEGER NOT NULL DEFAULT 1",
        )
    if not _has_column(conn, "outbox_rollback_fence", "message_fingerprint"):
        conn.execute(
            "ALTER TABLE outbox_rollback_fence ADD COLUMN message_fingerprint TEXT NOT NULL DEFAULT ''",
        )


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
        "emergency_fence_limitation": EMERGENCY_FENCE_LIMITATION,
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
        _ensure_fence_schema(conn)

        if _table_exists(conn, "messages") and _has_column(conn, "messages", "delivery_state"):
            room_expr = "room_id" if _has_column(conn, "messages", "room_id") else "'' AS room_id"
            candidates = conn.execute(
                f"""SELECT id, from_id, to_id, {room_expr}, sent_at, text, delivery_state
                    FROM messages
                    WHERE delivered = 0
                      AND COALESCE(delivery_state, '') IN ('dismissed', 'quarantined_expired', 'quarantined_overflow')
                    ORDER BY id ASC""",
            ).fetchall()

            fence_rows: list[tuple[int, str, int, str, str, str]] = []
            update_rows: list[tuple[int, str]] = []
            for row in candidates:
                msg_id = int(row["id"])
                state = str(row["delivery_state"])
                if state not in NON_ACTIVE_STATES_SET:
                    raise RuntimeError(f"unexpected delivery_state {state!r} for message {msg_id}")
                fingerprint = _compute_message_fingerprint(
                    msg_id=msg_id,
                    from_id=row["from_id"],
                    to_id=row["to_id"],
                    room_id=row["room_id"],
                    sent_at=row["sent_at"],
                    text=row["text"],
                )
                fence_rows.append((msg_id, state, 1, fingerprint, sealed_at, clean_reason))
                update_rows.append((msg_id, state))
                sealed_now_by_state[state] += 1
                sealed_now_ids.append(msg_id)

            if fence_rows:
                conn.executemany(
                    """INSERT INTO outbox_rollback_fence
                         (message_id, original_delivery_state, sealed_delivered, message_fingerprint, sealed_at, reason)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(message_id) DO UPDATE SET
                         original_delivery_state = excluded.original_delivery_state,
                         sealed_delivered = excluded.sealed_delivered,
                         message_fingerprint = excluded.message_fingerprint,
                         sealed_at = excluded.sealed_at,
                         reason = excluded.reason""",
                    fence_rows,
                )
                for msg_id, state in update_rows:
                    cur = conn.execute(
                        """UPDATE messages
                           SET delivered = 1
                           WHERE id = ?
                             AND delivered = 0
                             AND COALESCE(delivery_state, '') = ?""",
                        (msg_id, state),
                    )
                    if cur.rowcount != 1:
                        raise RuntimeError(
                            f"CAS seal update failed for message {msg_id}: expected rowcount 1, got {cur.rowcount}",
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
        "emergency_fence_limitation": EMERGENCY_FENCE_LIMITATION,
    }
    return 0, payload


def run_unseal(db_path: Path) -> tuple[int, dict[str, object]]:
    restored_by_state = _empty_breakdown()
    restored_ids: list[int] = []

    conn = _open_readwrite(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")

        if _table_exists(conn, "outbox_rollback_fence"):
            if not (_table_exists(conn, "messages") and _has_column(conn, "messages", "delivery_state")):
                raise RuntimeError("messages.delivery_state column is required before unsealing")

            has_sealed_delivered = _has_column(conn, "outbox_rollback_fence", "sealed_delivered")
            has_fingerprint = _has_column(conn, "outbox_rollback_fence", "message_fingerprint")
            sealed_deliv_expr = "sealed_delivered" if has_sealed_delivered else "1 AS sealed_delivered"
            fp_expr = "message_fingerprint" if has_fingerprint else "'' AS message_fingerprint"

            fence_rows = conn.execute(
                f"""SELECT message_id, original_delivery_state, {sealed_deliv_expr}, {fp_expr}
                    FROM outbox_rollback_fence
                    ORDER BY message_id ASC""",
            ).fetchall()

            room_expr = "room_id" if _has_column(conn, "messages", "room_id") else "'' AS room_id"

            missing_ids: list[int] = []
            fingerprint_mismatches: list[dict[str, object]] = []
            state_mismatches: list[dict[str, object]] = []
            validated_rows: list[tuple[int, str, int]] = []

            # Phase 1: Validate EVERY fenced row BEFORE any UPDATE or DELETE.
            for row in fence_rows:
                msg_id = int(row["message_id"])
                orig_state = str(row["original_delivery_state"] or "")
                raw_sealed_deliv = row["sealed_delivered"]
                expected_sealed_delivered = int(raw_sealed_deliv) if raw_sealed_deliv is not None else -1
                stored_fp = str(row["message_fingerprint"] or "").strip()

                msg_row = conn.execute(
                    f"""SELECT id, from_id, to_id, {room_expr}, sent_at, text, delivered, delivery_state
                        FROM messages
                        WHERE id = ?""",
                    (msg_id,),
                ).fetchone()

                if msg_row is None:
                    missing_ids.append(msg_id)
                    continue

                actual_fp = _compute_message_fingerprint(
                    msg_id=int(msg_row["id"]),
                    from_id=msg_row["from_id"],
                    to_id=msg_row["to_id"],
                    room_id=msg_row["room_id"],
                    sent_at=msg_row["sent_at"],
                    text=msg_row["text"],
                )
                if not stored_fp:
                    fingerprint_mismatches.append(
                        {
                            "message_id": msg_id,
                            "reason": "empty_stored_fingerprint",
                            "expected_fingerprint": "",
                            "actual_fingerprint": actual_fp,
                        },
                    )
                elif stored_fp != actual_fp:
                    fingerprint_mismatches.append(
                        {
                            "message_id": msg_id,
                            "reason": "fingerprint_mismatch",
                            "expected_fingerprint": stored_fp,
                            "actual_fingerprint": actual_fp,
                        },
                    )

                actual_delivered = int(msg_row["delivered"]) if msg_row["delivered"] is not None else None
                actual_state = str(msg_row["delivery_state"] or "")
                valid_fence_expectation = (
                    expected_sealed_delivered == 1 and orig_state in NON_ACTIVE_STATES_SET
                )
                if (
                    not valid_fence_expectation
                    or actual_delivered != expected_sealed_delivered
                    or actual_state != orig_state
                ):
                    state_mismatches.append(
                        {
                            "message_id": msg_id,
                            "expected_delivered": expected_sealed_delivered,
                            "actual_delivered": actual_delivered,
                            "expected_delivery_state": orig_state,
                            "actual_delivery_state": actual_state,
                        },
                    )

                validated_rows.append((msg_id, orig_state, expected_sealed_delivered))

            if missing_ids or fingerprint_mismatches or state_mismatches:
                conn.execute("ROLLBACK")
                error_payload: dict[str, object] = {
                    "ok": False,
                    "command": "unseal",
                    "db": str(db_path),
                    "error": (
                        "unseal CAS validation failed; transaction rolled back and all "
                        "messages and outbox_rollback_fence rows were left untouched"
                    ),
                    "rolled_back": True,
                    "checked_fence_count": len(fence_rows),
                    "missing_ids": missing_ids,
                    "fingerprint_mismatches": fingerprint_mismatches,
                    "state_mismatches": state_mismatches,
                    "recommended_path": RECOMMENDED_PATH,
                    "emergency_fence_limitation": EMERGENCY_FENCE_LIMITATION,
                }
                return 3, error_payload

            # Phase 2: All fenced rows passed CAS validation; atomically restore and clear fence.
            for msg_id, orig_state, expected_sealed_delivered in validated_rows:
                cur = conn.execute(
                    """UPDATE messages
                       SET delivered = 0, delivery_state = ?
                       WHERE id = ?
                         AND delivered = ?
                         AND COALESCE(delivery_state, '') = ?""",
                    (orig_state, msg_id, expected_sealed_delivered, orig_state),
                )
                if cur.rowcount != 1:
                    raise RuntimeError(
                        f"CAS unseal update failed for message {msg_id}: expected rowcount 1, got {cur.rowcount}",
                    )
                restored_by_state[orig_state] += 1
                restored_ids.append(msg_id)

            del_cur = conn.execute("DELETE FROM outbox_rollback_fence")
            if del_cur.rowcount != len(validated_rows):
                raise RuntimeError(
                    f"CAS unseal fence delete mismatch: expected {len(validated_rows)}, deleted {del_cur.rowcount}",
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
        "remaining_sealed_count": sealed_total,
        "unsealed_non_active_count": unsealed_total,
        "by_state": by_state,
        "legacy_rollback_safe": unsealed_total == 0,
        "recommended_path": RECOMMENDED_PATH,
        "emergency_fence_limitation": EMERGENCY_FENCE_LIMITATION,
    }
    return 0, payload


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Rollback-compatibility preflight and emergency delivery-only seal/unseal fence "
            "for PR #527 bot outbox states. Strongly prefer forward-fix or a delivery_state-aware "
            "compatibility broker over emergency legacy downgrade."
        ),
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
        help=(
            "Emergency delivery-only fence: atomically record fingerprints and set delivered=1 "
            "for dismissed/quarantined rows before an unavoidable downgrade to a pre-#527 broker "
            "(downgraded broker will see sealed rows as delivered=1 in delivery/unanswered stats "
            "until unsealed)."
        ),
    )
    p_seal.add_argument(
        "--reason",
        default="legacy_broker_rollback",
        help="Audit reason recorded in outbox_rollback_fence (default: legacy_broker_rollback).",
    )
    p_seal.add_argument(
        CONFIRM_FLAG,
        action="store_true",
        default=False,
        help="Required operator confirmation that the broker service is stopped and the SQLite DB is backed up.",
    )
    p_unseal = sub.add_parser(
        "unseal",
        help=(
            "All-or-nothing atomic CAS restore of exact delivered=0 and original delivery_state "
            "from outbox_rollback_fence on return to #527+ (rolls back and exits 3 on any mismatch)."
        ),
    )
    p_unseal.add_argument(
        CONFIRM_FLAG,
        action="store_true",
        default=False,
        help="Required operator confirmation that the broker service is stopped and the SQLite DB is backed up.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    db_path: Path = args.db

    if args.command in ("seal", "unseal") and not getattr(args, "confirm_service_stopped_and_backed_up", False):
        print(
            json.dumps(
                {
                    "ok": False,
                    "command": args.command,
                    "db": str(db_path),
                    "required_flag": CONFIRM_FLAG,
                    "error": (
                        f"Refusing to run '{args.command}' without {CONFIRM_FLAG}. "
                        "Stop the broker service and take a verified SQLite backup first."
                    ),
                    "recommended_path": RECOMMENDED_PATH,
                    "emergency_fence_limitation": EMERGENCY_FENCE_LIMITATION,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        return 2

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
