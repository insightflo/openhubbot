from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_GUIDELINES = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/guidelines.rs").read_text()
TS = (ROOT / "hubbot_engine.ts").read_text()
SHARED_TS = (ROOT / "hubbot_shared.ts").read_text()

PRINCIPLE = "대화·계획·일정 판단 전 [확정 결정 · 공유 진척 (SSOT · 재질문 금지)]을 최우선 확인하고, 확정(decided)·완료(done)·중단/포기(dropped)로 기록된 사안은 절대 되묻거나 폐기된 구 계획으로 되돌리지 마라."


def test_core_ops_principle_is_byte_identical():
    assert PRINCIPLE in RUST_GUIDELINES
    assert PRINCIPLE in SHARED_TS


def test_ts_shared_state_formatter_contract_and_prompt_injection():
    for fragment in (
        "export function formatSharedStatesContextBlock",
        "decided: 0, blocked: 1, in_progress: 2, done: 3, dropped: 4",
        "idNumber(b.id) - idNumber(a.id)",
        "formatIsoInUserTimeZone(state.updated_at, tzName)",
        "redactSecrets(value ?? \"\")",
        "slice(0, 12)",
        "formatSharedStatesContextBlock(input.sharedStates",
        "formatSharedStatesContextBlock(sharedStates, tzName)",
        "this.buildRoutineSystemPrompt(routine, tzName)",
    ):
        assert fragment in TS


def test_rust_context_and_both_prompt_paths_are_wired():
    broker = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/broker_client.rs").read_text()
    engine = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/engine.rs").read_text()
    assert engine.count("format_shared_states_context_block(") >= 3
    assert "shared_states: Vec<Value>" in broker
    assert "raw.shared_states" in broker
    assert "pub shared_states_block: String" in RUST_GUIDELINES
    assert "push_if_nonempty(&mut lines, &input.shared_states_block)" in RUST_GUIDELINES
