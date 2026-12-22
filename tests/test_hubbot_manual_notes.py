"""End-to-end tests for the Broker half of the Living Operator Manual.

Covers `GET/PUT/DELETE /api/hubbot/internal/manual-notes`:
  - Bearer auth (same gate as `/hubbot/memories`), CRUD, single-line normalization
  - Unicode codepoint length (emoji counts as one)
  - optimistic CAS (`expected_revision_ms`) and monotonic `revision_ms`
  - secret/PII rejection (`422`, generic body never echoes the value) and the
    explicit allow-list for placeholders, flags, ISO dates, semver and IPs
  - `source_bot` is always `hubbot` (caller value ignored)
  - Dreaming ONLY flags stale/version-mismatched notes (never deactivates)

Runs against a real local Bun broker subprocess. This surface does not use the
Rust sidecar, so `env_overrides` points `HUBBOT_RUST_URL` at a closed port to
keep the suite runnable without building `peers-hubbot`.
"""

from __future__ import annotations

import json
import time
import unittest
from typing import Any

from tests.test_hubbot_ops import HubBotOpsTestCase

MANUAL_PATH = "/api/hubbot/internal/manual-notes"
SAFE_EVIDENCE = "verified by operator smoke check"


class HubBotManualNotesTestCase(HubBotOpsTestCase):
    # No Rust turn is exercised here; avoid spawning/requiring the sidecar.
    env_overrides = {"HUBBOT_RUST_URL": "http://127.0.0.1:1"}

    def put_note(
        self,
        topic: str,
        note: str,
        evidence: str = SAFE_EVIDENCE,
        *,
        expected: int | None = None,
        extra: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any]]:
        body: dict[str, Any] = {"topic": topic, "note": note, "evidence": evidence}
        if expected is not None:
            body["expected_revision_ms"] = expected
        if extra:
            body.update(extra)
        return self.request("PUT", MANUAL_PATH, body)

    def list_notes(self, topic: str | None = None) -> dict[str, Any]:
        suffix = f"?topic={topic}" if topic is not None else ""
        status, payload = self.request("GET", f"{MANUAL_PATH}{suffix}")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload.get("ok"))
        self.assertIn("hub_version", payload)
        return payload



class ManualNotesAuthTests(HubBotManualNotesTestCase):
    def test_get_put_delete_require_bearer_token(self) -> None:
        status, payload = self.request("GET", MANUAL_PATH, token=None)
        self.assertEqual(status, 401, payload)
        status, payload = self.request(
            "PUT",
            MANUAL_PATH,
            {"topic": "overview", "note": "hello", "evidence": SAFE_EVIDENCE},
            token=None,
        )
        self.assertEqual(status, 401, payload)
        status, payload = self.request(
            "DELETE",
            f"{MANUAL_PATH}?topic=overview&expected_revision_ms=1",
            token=None,
        )
        self.assertEqual(status, 401, payload)

    def test_unprefixed_alias_requires_bearer_token(self) -> None:
        status, payload = self.request("GET", "/hubbot/internal/manual-notes", token=None)
        self.assertEqual(status, 401, payload)


class ManualNotesCrudTests(HubBotManualNotesTestCase):
    def test_crud_and_alias(self) -> None:
        initial = self.list_notes()
        self.assertEqual(initial["notes"], [])

        status, payload = self.put_note("cli", "peers connect --cli works")
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["hub_version"], initial["hub_version"])
        note = payload["note"]
        self.assertEqual(note["topic"], "cli")
        self.assertEqual(note["note"], "peers connect --cli works")
        self.assertEqual(note["evidence"], SAFE_EVIDENCE)
        self.assertEqual(note["revision_ms"], note["updated_at"])
        self.assertGreater(note["revision_ms"], 0)

        listed = self.list_notes()
        self.assertEqual([n["id"] for n in listed["notes"]], [note["id"]])

        filtered = self.list_notes("cli")
        self.assertEqual([n["id"] for n in filtered["notes"]], [note["id"]])
        self.assertEqual(self.list_notes("overview")["notes"], [])

        status, payload = self.request("GET", f"{MANUAL_PATH}?topic=not_a_topic")
        self.assertEqual(status, 400, payload)

        # The unprefixed client alias resolves to the same API surface.
        status, payload = self.request("GET", "/hubbot/internal/manual-notes")
        self.assertEqual(status, 200, payload)
        self.assertEqual([n["id"] for n in payload["notes"]], [note["id"]])

    def test_source_bot_is_always_hubbot(self) -> None:
        status, payload = self.put_note(
            "overview",
            "baseline manual is authoritative",
            extra={"source_bot": "malicious-caller"},
        )
        self.assertEqual(status, 200, payload)
        note_id = payload["note"]["id"]
        row = self.sqlite_one(
            "SELECT source_bot FROM hubbot_manual_notes WHERE id = ?", (note_id,)
        )
        self.assertEqual(row[0], "hubbot")

    def test_normalization_single_line(self) -> None:
        raw = "alpha\nbeta\r\n\tgamma\u2028delta\u2029epsilon\x00\x07\x7f" \
              "\u0080\u0085\u0098\u009f" \
              "\u202eflipped\u2066isolated\u2069\u200e\u200f\u061c\u200b\u200c\u200d\ufeff end"
        status, payload = self.put_note("herdr", raw)
        self.assertEqual(status, 200, payload)
        normalized = payload["note"]["note"]
        self.assertNotIn("\n", normalized)
        self.assertNotIn("\r", normalized)
        self.assertNotIn("\u2028", normalized)
        self.assertNotIn("\u202e", normalized)
        self.assertNotIn("\u2066", normalized)
        self.assertNotIn("\u200b", normalized)
        self.assertNotIn("\ufeff", normalized)
        for c1 in ("\u0080", "\u0085", "\u0098", "\u009f"):
            self.assertNotIn(c1, normalized)
        # Whitespace separators become a space instead of fusing words.
        self.assertTrue(normalized.startswith("alpha beta gamma delta epsilon"))
        self.assertTrue(normalized.endswith("flippedisolated end"))
        self.assertEqual(normalized.count("  "), 0)

        # Newlines never fuse adjacent words.
        status, payload = self.put_note("openbot", "first\nsecond")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["note"]["note"], "first second")

    def test_evidence_normalized_and_bounded(self) -> None:
        status, payload = self.put_note("acp", "uses acp transport", evidence="short")
        self.assertEqual(status, 400, payload)
        status, payload = self.put_note("acp", "uses acp transport", evidence="  a   b  ")
        self.assertEqual(status, 400, payload)

    def test_codepoint_length_counts_emoji(self) -> None:
        status, payload = self.put_note("overview", "😀" * 600)
        self.assertEqual(status, 200, payload)
        self.assertEqual(len(list(payload["note"]["note"])), 600)

        status, payload = self.put_note("service", "😀" * 601)
        self.assertEqual(status, 400, payload)

        status, payload = self.put_note("troubleshooting", "")
        self.assertEqual(status, 400, payload)


class ManualNotesCasTests(HubBotManualNotesTestCase):
    def test_first_write_without_expected_succeeds(self) -> None:
        status, payload = self.put_note("overview", "first note")
        self.assertEqual(status, 200, payload)
        self.assertGreater(payload["note"]["revision_ms"], 0)

    def test_cas_mismatch_conflict_success_and_supersede(self) -> None:
        status, first = self.put_note("overview", "version one")
        self.assertEqual(status, 200, first)
        first_rev = first["note"]["revision_ms"]
        first_id = first["note"]["id"]

        # Second write without expected_revision_ms must conflict and return existing.
        status, conflict = self.put_note("overview", "version two")
        self.assertEqual(status, 409, conflict)
        self.assertEqual(conflict["error"], "manual_note_conflict")
        self.assertEqual(conflict["existing"]["id"], first_id)
        self.assertEqual(conflict["existing"]["revision_ms"], first_rev)

        # Wrong expected_revision_ms also conflicts.
        status, conflict = self.put_note("overview", "version two", expected=first_rev + 1)
        self.assertEqual(status, 409, conflict)
        self.assertEqual(conflict["existing"]["id"], first_id)

        # Matching expected_revision_ms succeeds with a monotonic revision.
        status, second = self.put_note("overview", "version two", expected=first_rev)
        self.assertEqual(status, 200, second)
        second_note = second["note"]
        self.assertNotEqual(second_note["id"], first_id)
        self.assertGreater(second_note["revision_ms"], first_rev)
        self.assertEqual(second_note["revision_ms"], second_note["updated_at"])

        old_row = self.sqlite_one(
            "SELECT active, superseded_by FROM hubbot_manual_notes WHERE id = ?",
            (first_id,),
        )
        self.assertEqual(old_row[0], 0)
        self.assertEqual(old_row[1], second_note["id"])
        new_row = self.sqlite_one(
            "SELECT active, superseded_by FROM hubbot_manual_notes WHERE id = ?",
            (second_note["id"],),
        )
        self.assertEqual(new_row[0], 1)

        listed = self.list_notes("overview")["notes"]
        self.assertEqual([n["id"] for n in listed], [second_note["id"]])

    def test_expected_revision_when_no_active_row_conflicts_with_null_existing(self) -> None:
        status, payload = self.put_note("openbot", "new note", expected=1234567890)
        self.assertEqual(status, 409, payload)
        self.assertEqual(payload["error"], "manual_note_conflict")
        self.assertIn("existing", payload)
        self.assertIsNone(payload["existing"])
        self.assertEqual(self.list_notes("openbot")["notes"], [])

    def test_clear_requires_matching_revision(self) -> None:
        status, payload = self.put_note("cli", "keep this until cleared")
        self.assertEqual(status, 200, payload)
        rev = payload["note"]["revision_ms"]
        note_id = payload["note"]["id"]

        status, payload = self.request(
            "DELETE", f"{MANUAL_PATH}?topic=cli&expected_revision_ms=abc"
        )
        self.assertEqual(status, 400, payload)
        status, payload = self.request("DELETE", f"{MANUAL_PATH}?topic=cli")
        self.assertEqual(status, 400, payload)

        status, conflict = self.request(
            "DELETE", f"{MANUAL_PATH}?topic=cli&expected_revision_ms={rev + 5}"
        )
        self.assertEqual(status, 409, conflict)
        self.assertEqual(conflict["existing"]["revision_ms"], rev)

        status, cleared = self.request(
            "DELETE", f"{MANUAL_PATH}?topic=cli&expected_revision_ms={rev}"
        )
        self.assertEqual(status, 200, cleared)
        self.assertEqual(cleared, {"ok": True, "deactivated": True, "topic": "cli"})
        self.assertEqual(self.list_notes("cli")["notes"], [])
        row = self.sqlite_one(
            "SELECT active FROM hubbot_manual_notes WHERE id = ?",
            (note_id,),
        )
        self.assertEqual(row[0], 0)

        # Clearing with no active row conflicts with existing: null.
        status, again = self.request(
            "DELETE", f"{MANUAL_PATH}?topic=cli&expected_revision_ms={rev}"
        )
        self.assertEqual(status, 409, again)
        self.assertIn("existing", again)
        self.assertIsNone(again["existing"])

    def test_clear_falls_back_to_json_body(self) -> None:
        status, payload = self.put_note("acp", "clear via json body")
        self.assertEqual(status, 200, payload)
        rev = payload["note"]["revision_ms"]
        status, cleared = self.request(
            "DELETE",
            MANUAL_PATH,
            {"topic": "acp", "expected_revision_ms": rev},
        )
        self.assertEqual(status, 200, cleared)
        self.assertTrue(cleared["deactivated"])


class ManualNotesSecretPiiTests(HubBotManualNotesTestCase):
    def _assert_rejected(self, note: str, evidence: str = SAFE_EVIDENCE, secret: str | None = None) -> None:
        status, payload = self.put_note("overview", note, evidence)
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload["error"], "note_contains_secret_or_pii")
        serialized = json.dumps(payload)
        probe = secret if secret is not None else note
        if probe:
            self.assertNotIn(probe, serialized)
        self.assertEqual(self.list_notes("overview")["notes"], [])

    def test_rejects_live_hub_token(self) -> None:
        self._assert_rejected(
            f"hub token is test-hubbot-ops-token here",
            secret="test-hubbot-ops-token",
        )

    def test_rejects_known_secret_formats(self) -> None:
        cases = [
            ("use key sk-abcdefghijklmnopqrst", "sk-abcdefghijklmnopqrst"),
            ("Authorization: Bearer abcdefgh12345678", "abcdefgh12345678"),
            ("-----BEGIN RSA PRIVATE KEY-----", "PRIVATE KEY"),
            ("API_KEY=realval12345", "realval12345"),
            ("API_KEY = realval123", "realval123"),
            ("TOKEN = secret123", "secret123"),
            ("run --api-key realval123", "realval123"),
            ("ghp_abcdefghijklmnopqrstuvwxyz012345", "ghp_abcdefghijklmnopqrstuvwxyz012345"),
            ("github_pat_1234567890abcdefghij", "github_pat_1234567890abcdefghij"),
            ("AKIAABCDEFGHIJKLMNOP", "AKIAABCDEFGHIJKLMNOP"),
        ]
        for note, secret in cases:
            with self.subTest(note=note):
                self._assert_rejected(note, secret=secret)

    def test_rejects_pii_email_and_phone(self) -> None:
        self._assert_rejected("contact ops@hubbot.example for access", secret="ops@hubbot.example")
        self._assert_rejected("call 010-1234-5678 now", secret="010-1234-5678")
        self._assert_rejected("office 02-1234-5678", secret="02-1234-5678")
        self._assert_rejected("dial +82 10 1234 5678", secret="+82 10 1234 5678")
        # Secrets in evidence are rejected too, and never echoed.
        self._assert_rejected("safe note text", evidence="evidence API_KEY=realval12345", secret="realval12345")

    def test_allows_placeholders_flags_dates_semver_and_ips(self) -> None:
        safe_notes = [
            ("overview", "set HUBBOT_EXTENDED_TOOLS=1 before running"),
            ("herdr", "auth via CLAUDE_PEERS_BROKER_AUTH=<token>"),
            ("cli", 'run with --api-key "$SERVICE_API_KEY"'),
            ("openbot", "release 2026-12-22 version 0.8.65 / 1.97.1 on 127.0.0.1"),
            ("acp", "Bearer authentication and Bearer authorization are plain English"),
        ]
        for topic, note in safe_notes:
            with self.subTest(note=note):
                status, payload = self.put_note(topic, note)
                self.assertEqual(status, 200, payload)
                self.assertEqual(payload["note"]["note"], note)


class ManualNotesDreamingTests(HubBotManualNotesTestCase):
    def test_dream_flags_stale_and_version_mismatch_without_deactivating(self) -> None:
        current_version = self.list_notes()["hub_version"]

        status, stale = self.put_note("overview", "old manual note", evidence="old evidence text")
        self.assertEqual(status, 200, stale)
        stale_id = stale["note"]["id"]

        status, mismatch = self.put_note("cli", "versioned manual note", evidence="version evidence")
        self.assertEqual(status, 200, mismatch)
        mismatch_id = mismatch["note"]["id"]

        status, fresh = self.put_note("acp", "fresh manual note", evidence="fresh evidence text")
        self.assertEqual(status, 200, fresh)
        fresh_id = fresh["note"]["id"]
        self.assertEqual(fresh["note"]["hub_version"], current_version)

        stale_ts = int(time.time() * 1000) - 40 * 24 * 60 * 60 * 1000
        self.sqlite_exec(
            "UPDATE hubbot_manual_notes SET updated_at = ? WHERE id = ?",
            (stale_ts, stale_id),
        )
        self.sqlite_exec(
            "UPDATE hubbot_manual_notes SET hub_version = ? WHERE id = ?",
            ("0.0.1-ancient", mismatch_id),
        )

        status, payload = self.request("POST", "/api/hubbot/dream", {"dry_run": False})
        self.assertEqual(status, 200, payload)
        dream = payload["dream"]
        self.assertFalse(dream["dry_run"])
        self.assertIn("매뉴얼 점검 필요", dream["summary"])
        self.assertEqual([n["id"] for n in dream["manual_notes_stale"]], [stale_id])
        self.assertEqual([n["id"] for n in dream["manual_notes_version_mismatch"]], [mismatch_id])

        row = self.sqlite_one(
            "SELECT details_json FROM hubbot_dream_runs ORDER BY id DESC LIMIT 1"
        )
        details = json.loads(row[0])
        self.assertEqual(details["manual_notes_stale_count"], 1)
        self.assertEqual(details["manual_notes_version_mismatch_count"], 1)
        self.assertEqual([n["id"] for n in details["manual_notes_stale"]], [stale_id])
        self.assertEqual(
            [n["id"] for n in details["manual_notes_version_mismatch"]], [mismatch_id]
        )
        flagged_ids = {stale_id, mismatch_id, fresh_id}
        # Fresh, matching note is not flagged.
        self.assertNotIn(fresh_id, [n["id"] for n in details["manual_notes_stale"]])
        self.assertNotIn(
            fresh_id, [n["id"] for n in details["manual_notes_version_mismatch"]]
        )

        # FLAG ONLY: every note (including stale and mismatched) stays active.
        for note_id in flagged_ids:
            active = self.sqlite_one(
                "SELECT active FROM hubbot_manual_notes WHERE id = ?", (note_id,)
            )[0]
            self.assertEqual(active, 1, f"note {note_id} must remain active")
        listed_ids = {n["id"] for n in self.list_notes()["notes"]}
        self.assertEqual(listed_ids, flagged_ids)


if __name__ == "__main__":
    unittest.main()
