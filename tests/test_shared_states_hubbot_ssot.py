from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST_GUIDELINES = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/guidelines.rs").read_text()
RUST_ENGINE = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/engine.rs").read_text()
SHARED_TS = (ROOT / "hubbot_shared.ts").read_text()

PRINCIPLE = "대화·계획·일정 판단 전 [확정 결정 · 공유 진척 (SSOT · 재질문 금지)]을 최우선 확인하고, 확정(decided)·완료(done)·중단/포기(dropped)로 기록된 사안은 절대 되묻거나 폐기된 구 계획으로 되돌리지 마라."


def test_core_ops_principle_is_byte_identical():
    assert PRINCIPLE in RUST_GUIDELINES
    assert PRINCIPLE in SHARED_TS


def test_ts_shared_state_formatter_contract_and_prompt_injection():
    # Rust SSOT: the shared-state formatter contract (priority sort, id
    # tie-break, per-field redaction, 12-row cap, SSOT header) plus its prompt
    # injection points in both the chat and routine system-prompt paths.
    for engine_fragment in (
        "fn format_shared_states_context_block(",
        '"decided" => 0,',
        '"in_progress" => 2,',
        '"dropped" => 4,',
        ".then_with(|| id_number(b).total_cmp(&id_number(a)))",
        "format_iso_in_user_tz(updated_at, user_tz)",
        'clip_chars(&redactor.redact(field("topic")), 60)',
        ".take(12)",
        "[확정 결정 · 공유 진척 (SSOT · 재질문 금지)]",
        "shared_states_block: if include_long_context_details",
        "format_closed_facts_context_block(",
        "format_shared_states_context_block(&context.shared_states, &focus, user_tz, redactor)",
        "build_routine_system_prompt(meta, context, peers,",
    ):
        assert engine_fragment in RUST_ENGINE
    # guidelines.rs is the prompt-injection sink for the formatter output.
    assert "pub shared_states_block: String" in RUST_GUIDELINES


def test_rust_context_and_both_prompt_paths_are_wired():
    broker = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/broker_client.rs").read_text()
    engine = (ROOT / "services/hubbot-rust/crates/hubbot-rig/src/engine.rs").read_text()
    assert engine.count("format_closed_facts_context_block(") >= 3
    assert engine.count("format_shared_states_context_block(") >= 2
    assert "shared_states: Vec<Value>" in broker
    assert "raw.shared_states" in broker
    assert "pub shared_states_block: String" in RUST_GUIDELINES
    assert "push_if_nonempty(&mut lines, &input.shared_states_block)" in RUST_GUIDELINES
