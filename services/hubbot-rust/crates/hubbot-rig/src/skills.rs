//! Built-in HubBot COO skill registry and prompt-budget renderer.
//!
//! The registry mirrors the deployment-safe Bun operating pack. The Rust crate
//! only needs the compact prompt fragments here; database-backed dreaming and
//! evolution workflows remain behind the broker boundary.

use std::collections::HashSet;

/// Character budget for the `[활성 운영 스킬]` prompt section.
pub const PROMPT_SECTION_MAX_CHARS: usize = 2400;

/// One built-in operating skill exposed to the HubBot system prompt.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct HubBotBuiltinSkill {
    pub id: &'static str,
    pub name: &'static str,
    pub category: &'static str,
    pub license: &'static str,
    pub source_url: &'static str,
    pub summary: &'static str,
    pub prompt: &'static str,
}

/// The eight built-in COO skills in stable registry order.
pub const HUBBOT_BUILTIN_SKILLS: &[HubBotBuiltinSkill] = &[
    HubBotBuiltinSkill {
        id: "pstack",
        name: "pstack (품질·병렬 실행 규율)",
        category: "execution",
        license: "MIT",
        source_url: "https://github.com/cursor/plugins/tree/main/pstack",
        summary: "근본 원인 우선, 파급 범위 확인, 위임 작업의 명시적 검증 기준, 반복 교훈의 구조화.",
        prompt: "pstack: 근본원인 먼저·파급범위 확인·위임마다 검증기준 명시·군더더기 금지·되돌릴 수 있는 일은 사람 기다리지 않기·반복 교훈은 구조로.",
    },
    HubBotBuiltinSkill {
        id: "neverstuck",
        name: "NeverStuck (반복 막힘·루프 탈출)",
        category: "reliability",
        license: "MIT",
        source_url: "https://github.com/chldbwnstm/NeverStuck",
        summary: "2회 이상 실패/정체 시 원인 메커니즘 진단, 경쟁 가설, 반증 가능한 실험 1개 후 재시도.",
        prompt: "neverstuck: 2회 이상 실패/정체 시 눈대중 파라미터 조정·증상 패치 금지. 원인 메커니즘 진단+경쟁 가설+반증 가능한 실험 1개 후 재시도.",
    },
    HubBotBuiltinSkill {
        id: "mistology",
        name: "MISTOLOGY (오답 온톨로지·검증 기억)",
        category: "memory",
        license: "Apache-2.0",
        source_url: "https://github.com/chldbwnstm/mistology",
        summary: "검증된 교훈만 저장(evidence+verified), supersede 버전관리, 1~2홉 태그 프리플라이트, O(1) 토큰 캡.",
        prompt: "mistology: 검증된 교훈만(evidence+verified), 대체 시 supersede(Avoid 격리), 1~2홉 태그 프리플라이트, 토큰 상한 엄수.",
    },
    HubBotBuiltinSkill {
        id: "dreaming",
        name: "Dreaming (유휴 기억 통합·패턴 정제)",
        category: "memory",
        license: "Clean-room (AGPL-3.0)",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "유휴/요청 시 최근 메시지·업무·승인·기억을 스캔해 중복·모순·정체 패턴을 정리하고 감사 기록.",
        prompt: "dreaming: 유휴 시 중복 기억 병합·모순/노후 규칙 표시·반복 실패 패턴 추출, 모든 실행은 감사 테이블에 기록.",
    },
    HubBotBuiltinSkill {
        id: "rrsi",
        name: "RRSI (정규화 자기진화 하네스)",
        category: "governance",
        license: "Apache-2.0",
        source_url: "https://github.com/google-research/rrsi",
        summary: "하네스 자기개선 로그: 라운드당 제안 2개 상한, SHA-256 시도집합 중복 차단, 비평가 안전/누출 심사, prune 추적.",
        prompt: "rrsi: 자기개선 제안은 라운드당 최대 2개, SHA-256 시도집합 중복 금지, 비평가 안전/누출 심사 통과 필수, prune 추적.",
    },
    HubBotBuiltinSkill {
        id: "room_intel",
        name: "Room Intel (방·대화 선조회·근거 파악)",
        category: "coordination",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "업무 목록만 보지 않고 관련 그룹방·업무방·봇 1:1방의 최근 대화를 먼저 조회·검색해 실제 진행 상황과 산출물을 근거 기반으로 파악합니다.",
        prompt: "진행 여부·산출물·막힘을 보고하기 전 list_rooms·read_room_messages·search_messages로 관련 방·봇 대화를 먼저 확인하고, 업무 목록에 없더라도 방에 진행 흔적이 있으면 사실대로 구분해 보고한다.",
    },
    HubBotBuiltinSkill {
        id: "fleet_guard",
        name: "Fleet Guard (인프라·버전·폭주 자가 관리)",
        category: "operations",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "허브 대비 구버전 호스트·오프라인·API 끊김·작업 정체 봇을 진단하고 원격 업데이트·중단·재연결로 선제 관리합니다.",
        prompt: "봇·서버 이상이나 버전 차이를 점검할 때 fleet_health_audit로 구버전·오프라인·정체 봇을 먼저 파악하고, 원격 업데이트(update_peer)·폭주 중단(interrupt_peer)·재연결(reconnect_bot)로 복구를 제안한다(파괴적 변경은 승인 필수).",
    },
    HubBotBuiltinSkill {
        id: "deadline_loop",
        name: "Deadline & Decision Loop (루틴·마감·결정 폐루프)",
        category: "governance",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "정기 감시 요청은 예약 루틴으로 등록하고, 마감 임박 업무와 봇의 결정 요청을 승인 카드로 수거해 결정 즉시 해당 봇에 회신합니다.",
        prompt: "정기 감시·반복 보고는 create_routine으로 예약하고, 마감(due_at) 임박 업무와 봇 보고의 결정 필요 항목은 선택지형 승인 카드로 올려 사람 결정 즉시 해당 봇·그룹방에 전달해 작업을 재개시킨다.",
    },
];

fn skill_ids_default_or_requested(enabled_ids: &[String]) -> HashSet<String> {
    if enabled_ids.is_empty() {
        return HUBBOT_BUILTIN_SKILLS
            .iter()
            .map(|skill| skill.id.to_owned())
            .collect();
    }
    enabled_ids
        .iter()
        .map(|id| id.trim().to_owned())
        .filter(|id| !id.is_empty())
        .collect()
}

/// Render the compact active-skills prompt section within its hard character
/// budget. An empty `enabled_ids` slice means the deployment never stored an
/// explicit selection, so all eight built-ins are enabled by default.
pub fn render_active_skills_section(enabled_ids: &[String]) -> String {
    let enabled = skill_ids_default_or_requested(enabled_ids);
    if enabled.is_empty() {
        return String::new();
    }
    let header = "[활성 운영 스킬]";
    let mut lines = vec![header.to_owned()];
    let mut used = header.chars().count() + 1;
    for skill in HUBBOT_BUILTIN_SKILLS {
        if !enabled.contains(skill.id) {
            continue;
        }
        let line = format!("- {}", skill.prompt);
        let line_chars = line.chars().count() + 1;
        if used + line_chars > PROMPT_SECTION_MAX_CHARS {
            break;
        }
        lines.push(line);
        used += line_chars;
    }
    if lines.len() > 1 {
        lines.join("\n")
    } else {
        String::new()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn registry_contains_exactly_the_eight_coo_skills() {
        assert_eq!(HUBBOT_BUILTIN_SKILLS.len(), 8);
        let ids = HUBBOT_BUILTIN_SKILLS
            .iter()
            .map(|skill| skill.id)
            .collect::<Vec<_>>();
        assert_eq!(
            ids,
            vec![
                "pstack",
                "neverstuck",
                "mistology",
                "dreaming",
                "rrsi",
                "room_intel",
                "fleet_guard",
                "deadline_loop"
            ]
        );
    }

    #[test]
    fn empty_enabled_list_defaults_to_all_eight_within_budget() {
        let rendered = render_active_skills_section(&[]);
        assert!(rendered.starts_with("[활성 운영 스킬]"));
        assert!(rendered.chars().count() <= PROMPT_SECTION_MAX_CHARS);
        for skill in HUBBOT_BUILTIN_SKILLS {
            assert!(
                rendered.contains(skill.prompt),
                "missing skill {}",
                skill.id
            );
        }
    }

    #[test]
    fn explicit_selection_is_respected_and_unknown_ids_are_ignored() {
        let enabled = vec!["room_intel".to_owned(), "unknown".to_owned()];
        let rendered = render_active_skills_section(&enabled);
        assert!(rendered.contains("list_rooms"));
        assert!(!rendered.contains("neverstuck:"));
        assert!(rendered.chars().count() <= PROMPT_SECTION_MAX_CHARS);
    }

    #[test]
    fn renderer_never_emits_a_bare_header_or_overlong_section() {
        let enabled = vec!["unknown".to_owned()];
        assert_eq!(render_active_skills_section(&enabled), "");
        for skill in HUBBOT_BUILTIN_SKILLS {
            let rendered = render_active_skills_section(&[skill.id.to_owned()]);
            assert!(rendered.chars().count() <= PROMPT_SECTION_MAX_CHARS);
            assert!(rendered.lines().count() >= 2);
        }
    }
}
