#!/usr/bin/env python3
"""Issue #473 Phase 0-B Isolated Synthetic-Peer / Ephemeral-Hub Feasibility Probe.

Runs strictly against a local ephemeral SQLite broker (ZERO production DB, ZERO
production traffic, ZERO external service connections, ZERO secret output to
stdout/files). Measures:
  - Preview-safe GET/HEAD non-consumption & POST-body claim latency
  - Secure 0700/0600 per-peer credential persistence & multi-peer isolation
  - Network-drop safe reissue, active-peer reconnect guard, 401 stop_polling
  - Download-free POST /api/pairing/poll quiet-on-empty payload bytes & noise=0
  - Synthetic ping -> correlated room_id/reply_to_id reply -> idempotency dedup
  - Projected request count, bandwidth, and expected reply latency across
    realistic cloud-polling cadences (1m, 5m, 15m, 60m)
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BROKER_PATH = REPO_ROOT / "broker.remote-hub.ts"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http(
    base: str,
    method: str,
    path: str,
    body: dict | None = None,
    token: str | None = None,
) -> tuple[int, dict, int, float]:
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(f"{base}{path}", data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
            return resp.status, parsed, len(raw), elapsed_ms
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        try:
            parsed = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            parsed = {}
        return exc.code, parsed, len(raw), elapsed_ms


def _write_peer_cred_file(cred_dir: Path, peer_id: str, broker_url: str, token: str) -> tuple[Path, int, int]:
    cred_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(cred_dir, 0o700)
    path = cred_dir / f"{peer_id}.cred.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, json.dumps({"peer_id": peer_id, "broker_url": broker_url, "broker_auth": token}).encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)
    dir_mode = stat.S_IMODE(os.stat(cred_dir).st_mode)
    file_mode = stat.S_IMODE(os.stat(path).st_mode)
    return path, dir_mode, file_mode


def run_probe() -> dict:
    secrets_to_scrub: list[str] = []
    with tempfile.TemporaryDirectory(prefix="ohb-p0b-") as tmp_str:
        tmp = Path(tmp_str)
        db_path = tmp / "peers.db"
        cred_dir = tmp / "creds"
        port = _free_port()
        hub_token = secrets.token_hex(32)
        secrets_to_scrub.append(hub_token)
        base = f"http://127.0.0.1:{port}"

        env = os.environ.copy()
        env.pop("CLAUDE_PEERS_ALLOW_INSECURE_PUBLIC", None)
        env.update({
            "CLAUDE_PEERS_HOST": "127.0.0.1",
            "CLAUDE_PEERS_PORT": str(port),
            "CLAUDE_PEERS_DB": str(db_path),
            "CLAUDE_PEERS_HUB_TOKEN": hub_token,
        })
        proc = subprocess.Popen(
            ["bun", str(BROKER_PATH)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.time() + 15.0
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError("ephemeral broker exited early")
                try:
                    st, _, _, _ = _http(base, "GET", "/health")
                    if st == 200:
                        break
                except Exception:
                    time.sleep(0.05)
            else:
                raise RuntimeError("ephemeral broker startup timeout")

            # 1) Create synthetic human + two isolated synthetic cloud peers.
            _, human, _, _ = _http(base, "POST", "/api/peers", {"alias": "Synthetic-Owner", "role": "human", "kind": "peer"}, hub_token)
            _, dot_peer, _, _ = _http(base, "POST", "/api/peers", {"alias": "Synthetic-Dot-P0B", "role": "bot", "kind": "service", "service_config": {"adapter": "web", "endpoint": "https://synthetic-dot.example.invalid"}}, hub_token)
            _, peer_b, _, _ = _http(base, "POST", "/api/peers", {"alias": "Synthetic-Peer-B", "role": "bot", "kind": "service", "service_config": {"adapter": "web", "endpoint": "https://synthetic-peer-b.example.invalid"}}, hub_token)
            human_id = human["id"]
            dot_id = dot_peer["id"]
            peer_b_id = peer_b["id"]

            # 2) Pairing mint + previewer non-consumption + network-drop safe reissue.
            st_p1, p1, _, mint_ms = _http(base, "POST", f"/api/peers/{dot_id}/pairing", {"adapter_kind": "http_poll", "ttl_sec": 300}, hub_token)
            assert st_p1 == 201
            secrets_to_scrub.append(p1["code"])

            preview_statuses = []
            for _ in range(3):
                st_g, body_g, _, _ = _http(base, "GET", f"/pairing/{p1['code']}")
                preview_statuses.append((st_g, body_g.get("status"), "broker_auth" in body_g))
            assert all(x == (200, "ready", False) for x in preview_statuses)

            # Query-string code exposure guard (400 code_must_be_in_body).
            st_qs, qs_body, _, _ = _http(base, "POST", f"/api/pairing/claim?code={p1['code']}", {"code": p1["code"]})
            assert st_qs == 400 and qs_body.get("error") == "code_must_be_in_body"

            st_drop, drop_claim, _, _ = _http(base, "POST", "/api/pairing/claim", {"code": p1["code"]})
            assert st_drop == 200
            dropped_tok = drop_claim["broker_auth"]
            secrets_to_scrub.append(dropped_tok)
            st_drop_retry, _, _, _ = _http(base, "POST", "/api/pairing/claim", {"code": p1["code"]})
            assert st_drop_retry == 410

            # Safe reissue cleans up unused dropped token.
            st_p2, p2, _, _ = _http(base, "POST", f"/api/peers/{dot_id}/pairing", {"adapter_kind": "http_poll", "ttl_sec": 300}, hub_token)
            assert st_p2 == 201 and p2["revoked_unused_tokens"] == 1
            secrets_to_scrub.append(p2["code"])

            st_rev_poll, rev_body, _, _ = _http(base, "POST", "/api/pairing/poll", {}, dropped_tok)
            assert st_rev_poll == 401 and rev_body.get("stop_polling") is True

            # Claim final token & persist securely (0700 dir / 0600 per-peer file).
            st_c2, c2, _, claim_ms = _http(base, "POST", "/api/pairing/claim", {"code": p2["code"], "checkin_every_minutes": 5})
            assert st_c2 == 200
            dot_tok = c2["broker_auth"]
            secrets_to_scrub.append(dot_tok)

            _, p_b, _, _ = _http(base, "POST", f"/api/peers/{peer_b_id}/pairing", {"adapter_kind": "http_poll"}, hub_token)
            secrets_to_scrub.append(p_b["code"])
            _, c_b, _, _ = _http(base, "POST", "/api/pairing/claim", {"code": p_b["code"]})
            peer_b_tok = c_b["broker_auth"]
            secrets_to_scrub.append(peer_b_tok)

            path_a, dir_mode, file_mode_a = _write_peer_cred_file(cred_dir, dot_id, base, dot_tok)
            path_b, _, file_mode_b = _write_peer_cred_file(cred_dir, peer_b_id, base, peer_b_tok)
            multi_peer_isolated = (
                path_a != path_b
                and json.loads(path_a.read_text())["peer_id"] == dot_id
                and json.loads(path_b.read_text())["peer_id"] == peer_b_id
            )
            assert dir_mode == 0o700 and file_mode_a == 0o600 and file_mode_b == 0o600 and multi_peer_isolated

            # 3) Quiet-on-empty poll measurement (5 iterations).
            conn = sqlite3.connect(db_path)
            msg_before = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            idle_bytes: list[int] = []
            idle_ms: list[float] = []
            for _ in range(5):
                st_i, b_i, sz_i, ms_i = _http(base, "POST", "/api/pairing/poll", {"checkin_every_minutes": 5}, dot_tok)
                assert st_i == 200 and b_i["idle"] is True and b_i["messages"] == []
                idle_bytes.append(sz_i)
                idle_ms.append(ms_i)
            msg_after_idle = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            assert msg_before == msg_after_idle

            # Active-peer hijack guard check.
            st_hijack, hijack_body, _, _ = _http(base, "POST", f"/api/peers/{dot_id}/pairing", {"adapter_kind": "http_poll"}, hub_token)
            assert st_hijack == 409 and hijack_body.get("error") == "peer_active_reconnect_required"

            # 4) Operator challenge -> counterexamples fail closed -> poll -> verified respond -> idempotency retry -> quiet poll.
            room_id = f"direct:{dot_id}"
            # Peer token cannot mint a verification challenge (403).
            st_ch_forbid, _, _, _ = _http(base, "POST", "/api/pairing/challenge", {"peer_id": dot_id}, dot_tok)
            assert st_ch_forbid == 403

            st_ch, ch, _, _ = _http(
                base,
                "POST",
                "/api/pairing/challenge",
                {"peer_id": dot_id, "from_id": human_id, "ttl_sec": 300},
                hub_token,
            )
            assert st_ch == 201 and ch.get("ok") is True and ch["room_id"] == room_id
            ping_id = ch["message_id"]
            challenge_id = ch["challenge_id"]
            challenge_nonce = ch["nonce"]
            secrets_to_scrub.append(challenge_nonce)

            # Counterexample 1: Unpolled foreign peer B tries to reply in direct:<dot_id> to dot's message -> 403!
            st_foreign, foreign_body, _, _ = _http(
                base,
                "POST",
                "/api/pairing/respond",
                {"room_id": room_id, "reply_to_id": ping_id, "text": "synthetic foreign response"},
                peer_b_tok,
            )
            assert st_foreign == 403 and foreign_body.get("error") == "foreign_room_or_message_forbidden"
            _, peer_b_meta, _, _ = _http(base, "GET", f"/api/peers/{peer_b_id}/pairing", None, hub_token)
            assert peer_b_meta["adapter_state"]["last_poll_at"] is None
            assert peer_b_meta["adapter_state"]["last_delivery_at"] is None
            assert peer_b_meta["adapter_state"]["last_verified_at"] is None

            # Counterexample 2: Own challenge BEFORE poll never verifies (even with valid nonce).
            st_ch_pre, ch_pre, _, _ = _http(
                base,
                "POST",
                "/api/pairing/challenge",
                {"peer_id": dot_id, "from_id": human_id, "ttl_sec": 300},
                hub_token,
            )
            assert st_ch_pre == 201
            secrets_to_scrub.append(ch_pre["nonce"])
            st_pre, pre_body, _, _ = _http(
                base,
                "POST",
                "/api/pairing/respond",
                {
                    "room_id": room_id,
                    "reply_to_id": ch_pre["message_id"],
                    "challenge_id": ch_pre["challenge_id"],
                    "nonce": ch_pre["nonce"],
                    "text": "premature unpolled pong",
                },
                dot_tok,
            )
            assert st_pre == 201 and pre_body["verified_correlation"] is False and pre_body["last_verified_at"] is None

            # Legitimate poll delivers the fresh challenge message and stamps polled_at.
            st_poll, poll_data, poll_bytes, poll_ms = _http(base, "POST", "/api/pairing/poll", {"checkin_every_minutes": 5}, dot_tok)
            assert st_poll == 200 and poll_data["idle"] is False and ping_id in [m["id"] for m in poll_data["messages"]]

            # Counterexample 3: Wrong nonce after poll never verifies.
            st_bad_nonce, bad_nonce_body, _, _ = _http(
                base,
                "POST",
                "/api/pairing/respond",
                {
                    "room_id": room_id,
                    "reply_to_id": ping_id,
                    "challenge_id": challenge_id,
                    "nonce": "wrong-nonce-value",
                    "text": "wrong nonce pong",
                    "ack_reply_target": False,
                },
                dot_tok,
            )
            assert st_bad_nonce == 201 and bad_nonce_body["verified_correlation"] is False and bad_nonce_body["last_verified_at"] is None

            idem_key = f"p0b-ping-{ping_id}"
            st_rep, rep, _, rep_ms = _http(
                base,
                "POST",
                "/api/pairing/respond",
                {
                    "room_id": room_id,
                    "reply_to_id": ping_id,
                    "challenge_id": challenge_id,
                    "nonce": challenge_nonce,
                    "text": "Phase 0-B synthetic pong",
                    "idempotency_key": idem_key,
                },
                dot_tok,
            )
            assert st_rep == 201 and rep["duplicate"] is False and rep["verified_correlation"] is True and rep["last_verified_at"] is not None

            # Replaying the same challenge with a fresh request does NOT re-verify.
            st_replay, replay_body, _, _ = _http(
                base,
                "POST",
                "/api/pairing/respond",
                {
                    "room_id": room_id,
                    "reply_to_id": ping_id,
                    "challenge_id": challenge_id,
                    "nonce": challenge_nonce,
                    "text": "Phase 0-B challenge replay",
                },
                dot_tok,
            )
            assert st_replay == 201 and replay_body["verified_correlation"] is False

            st_rep_dup, rep_dup, _, _ = _http(
                base,
                "POST",
                "/api/pairing/respond",
                {
                    "room_id": room_id,
                    "reply_to_id": ping_id,
                    "challenge_id": challenge_id,
                    "nonce": challenge_nonce,
                    "text": "Phase 0-B synthetic pong",
                    "idempotency_key": idem_key,
                },
                dot_tok,
            )
            assert st_rep_dup == 200 and rep_dup["duplicate"] is True and rep_dup["message_id"] == rep["message_id"]

            st_post_idle, post_idle, _, _ = _http(base, "POST", "/api/pairing/poll", {}, dot_tok)
            assert st_post_idle == 200 and post_idle["idle"] is True

            _, state_meta, _, _ = _http(base, "GET", f"/api/peers/{dot_id}/pairing", None, hub_token)
            conn.close()

            avg_idle_bytes = round(sum(idle_bytes) / len(idle_bytes), 1)
            cadence_table = []
            for mins in (1, 5, 15, 60):
                polls_per_day = round(1440 / mins)
                daily_kb = round((polls_per_day * avg_idle_bytes) / 1024.0, 2)
                cadence_table.append({
                    "checkin_every_minutes": mins,
                    "polls_per_day": polls_per_day,
                    "idle_response_bytes_avg": avg_idle_bytes,
                    "estimated_idle_payload_kb_per_day": daily_kb,
                    "expected_avg_reply_delay_sec": mins * 30,
                    "expected_max_reply_delay_sec": mins * 60,
                })

            report = {
                "ok": True,
                "isolated_ephemeral_hub": True,
                "production_touched": False,
                "checks": {
                    "preview_get_non_consuming_3x": True,
                    "claim_query_string_code_rejected_400": True,
                    "post_body_claim_single_use": True,
                    "network_drop_safe_reissue_revoked_unused_tokens": p2["revoked_unused_tokens"],
                    "revoked_token_401_stop_polling": True,
                    "active_peer_hijack_blocked_409": True,
                    "cred_storage_modes": {"dir": oct(dir_mode), "file_a": oct(file_mode_a), "file_b": oct(file_mode_b), "multi_peer_isolated": multi_peer_isolated},
                    "quiet_on_empty_zero_db_noise": True,
                    "challenge_operator_only_403_for_peer": True,
                    "counterexample_foreign_room_blocked_403": True,
                    "counterexample_unpolled_never_verifies": True,
                    "counterexample_wrong_nonce_never_verifies": True,
                    "challenge_single_use_replay_never_reverifies": True,
                    "correlated_room_and_reply_to_id": rep["room_id"] == room_id and rep["reply_to_id"] == ping_id,
                    "challenge_verified_correlation": rep["verified_correlation"] is True,
                    "idempotency_key_duplicate_blocked": True,
                    "truthful_adapter_state": state_meta["adapter_state"],
                },
                "timings_ms": {
                    "pairing_mint_ms": round(mint_ms, 2),
                    "pairing_claim_ms": round(claim_ms, 2),
                    "idle_poll_avg_ms": round(sum(idle_ms) / len(idle_ms), 2),
                    "active_poll_ms": round(poll_ms, 2),
                    "correlated_respond_ms": round(rep_ms, 2),
                },
                "payload_bytes": {
                    "idle_poll_avg_bytes": avg_idle_bytes,
                    "active_1msg_poll_bytes": poll_bytes,
                },
                "cadence_projections": cadence_table,
            }

            serialized = json.dumps(report, ensure_ascii=False)
            for secret in secrets_to_scrub:
                if secret and secret in serialized:
                    raise RuntimeError("secret_leak_guard_triggered")
            for prefix in ("ohb_pt_", "ohb_pair_"):
                if prefix in serialized:
                    raise RuntimeError(f"secret_prefix_leak_guard_triggered: {prefix}")
            return report
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if proc.stderr:
                proc.stderr.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Issue #473 Phase 0-B isolated feasibility probe")
    parser.add_argument("--out", help="Optional JSON output path")
    args = parser.parse_args()
    report = run_probe()
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
