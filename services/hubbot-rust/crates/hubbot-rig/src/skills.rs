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

/// The thirteen built-in skills (eight COO skills plus five executive
/// secretary skills) in stable registry order.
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
        prompt: "진행 여부·산출물·막힘을 보고하기 전 list_rooms·read_room_messages·search_messages로 관련 방·봇 대화를 먼저 확인하고, 업무 목록에 없더라도 방에 진행 흔적이 있으면 사실대로 구분해 보고한다. (미참여 방·타 봇 1:1방은 list_rooms(kind=direct)로 찾아 읽기 전용)",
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
    HubBotBuiltinSkill {
        id: "executive_briefing",
        name: "Executive Briefing (임원 브리핑·의사결정 정리)",
        category: "executive",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "현재 사용자 시간대 기준으로 긴급·오늘 마감 → 사용자만 결정할 3건 이내(각 건 추천안 1줄) → 비서가 처리할 일 순으로 압축 보고하고 내부 개발 용어를 숨깁니다.",
        prompt: "executive_briefing: 보고는 항상 사용자 현재 시간대(current_time) 기준으로 환산하고, [긴급·오늘 마감 → 사용자만 결정할 3건 이내(추천안 1줄 포함) → 내가 처리할 일 → 참고] 순으로 간결히 정리한다. 수치·진행률·비교·흐름·구조 보고에는 ```chart(bar/line/donut/progress JSON)·```mermaid·```svg 시각 블록을 적극 활용하되, 도시에·scope·폐루프·probe·백그라운드 작업 #N·무분별한 #메시지ID 나열은 금지한다.",
    },
    HubBotBuiltinSkill {
        id: "delegation_boundary",
        name: "Delegation Boundary (비서 자율 vs 사용자 결정 경계)",
        category: "executive",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "외부 인증·결제·계정/토큰·최종 방향 결정만 사용자에게 올리고, 봇 무응답 확인·보고 독촉·자체 상태 점검은 비서가 맡아 처리하거나 실행을 제안합니다.",
        prompt: "delegation_boundary: 사용자 액션에는 본인인증·결제·토큰·계정·최종 의사결정만 올린다. 봇 무응답 핑·보고 독촉·자체 점검(ops_self_audit)·중복 기억 정리는 절대 사용자에게 떠넘기지 말고 직접 확인하거나 '제가 바로 진행할까요?'로 제안한다(대화형 확인 필요 턴에만 적용하고 백그라운드 봇 보고 통합 분석에는 붙이지 않는다). 조회·요약 요청 중 임의로 발신 확인 카드를 끼워 넣지 않는다. 선행 조사/확인 단계와 후행 제작/실행 단계가 의존 관계일 때는 1단계 담당 봇에만 먼저 확인을 요청하고, 회신 결과를 받은 뒤 2단계 봇에 지시한다. 선행 결과 확정 전에 후행 봇에게 일괄 발송하거나 사전 일정을 등록하지 않는다.",
    },
    HubBotBuiltinSkill {
        id: "proactive_followthrough",
        name: "Proactive Follow-through (마감 선제 챙김·선호 기억)",
        category: "executive",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "당일·D-1 마감을 최상단으로 끌어올리고, 과거 경보·메모는 현재 실시간 상태와 대조해 이미 해결된 항목을 자동 제외하며 사용자 선호를 일관되게 지킵니다.",
        prompt: "proactive_followthrough: 오늘·24시간 내 마감(due_at·메모 마감)은 보고 최상단에 강조하고, 과거 메모의 '오늘/내일'은 작성 시각 대비 현재 사용자 날짜로 재계산한다. 이미 해결·반영된 과거 경보나 승인 건은 최신 방 대화·ops_self_audit와 대조해 제외하고 사용자 선호·금지사항을 반복 질문하지 않는다. 시간별 봇 할 일은 통합 업무 원장(tasks SSOT)의 타임라인 뷰로만 다루고 upsert_bot_schedule/update_bot_schedule_status로 주제·제목·이유(why)와 상태(pending/done/hold/deferred)를 유지한다. 완료 보고는 review 확인을 거쳐 done을 확정하고, 업무↔타임라인 동기화는 브로커에 맡긴다.",
    },
    HubBotBuiltinSkill {
        id: "proactive_synthesis",
        name: "Proactive Synthesis (의도 추론·묶음 실행 제안)",
        category: "executive",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "최근 대화의 인물·조건·예외를 자동 상속하고, 관련 읽기 확인을 한 턴에 묶은 뒤 추론 의도와 묶음 실행안을 한 번의 확인으로 제시합니다.",
        prompt: "proactive_synthesis: 최근 대화의 인물·조건·예외는 자동 상속하고 재질문하지 않는다.\n관련 읽기 확인·교차검증은 한 턴에 묶어 실행한다.\n열린 질문 대신 추론 의도 1줄+묶음 실행안을 제시해 '응'으로 확인받고, 승인 전 외부 변경은 금지한다.",
    },
    HubBotBuiltinSkill {
        id: "problem_solving",
        name: "problem_solving (통합 문제해결 하네스 / Problem-Solving Harness)",
        category: "executive",
        license: "Apache-2.0",
        source_url: "https://github.com/insightflo/peers-bridge",
        summary: "갭 정의, 하늘(사실)·비(해석)·우산(행동) 분리, n Whys + MECE 트리, 영향도×난이도 2×2 우선순위, 피라미드 결론으로 문제를 구조적으로 풀고 긴 분석은 단일 스크롤 시각 HTML 보고서로 발행합니다.",
        prompt: "problem_solving: 갭 정의로 시작(현황 vs 목표를 수치·기준시점으로 고정), 하늘(사실)/비(해석)/우산(행동)으로 분리하고 하늘 칸에 추측·해석·당위 표현 금지, n Whys+MECE 트리로 원인·선택지를 중복·누락 없이 분해, 영향도×난이도 2×2 매트릭스로 Quick Win 선정, 결론·권고를 맨 앞에 두고 근거·다음 행동으로 닫기.",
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
/// explicit selection, so all thirteen built-ins are enabled by default.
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
    fn registry_contains_exactly_the_thirteen_builtin_skills() {
        assert_eq!(HUBBOT_BUILTIN_SKILLS.len(), 13);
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
                "deadline_loop",
                "executive_briefing",
                "delegation_boundary",
                "proactive_followthrough",
                "proactive_synthesis",
                "problem_solving"
            ]
        );
        let executive = HUBBOT_BUILTIN_SKILLS
            .iter()
            .filter(|skill| skill.category == "executive")
            .map(|skill| skill.id)
            .collect::<Vec<_>>();
        assert_eq!(
            executive,
            vec![
                "executive_briefing",
                "delegation_boundary",
                "proactive_followthrough",
                "proactive_synthesis",
                "problem_solving"
            ]
        );
    }

    #[test]
    fn executive_skills_carry_exact_markers_and_licensing() {
        for skill in HUBBOT_BUILTIN_SKILLS
            .iter()
            .filter(|skill| skill.category == "executive")
        {
            assert_eq!(skill.license, "Apache-2.0");
            assert_eq!(
                skill.source_url,
                "https://github.com/insightflo/peers-bridge"
            );
        }
        assert!(
            HUBBOT_BUILTIN_SKILLS
                .iter()
                .any(|skill| skill.id == "executive_briefing"
                    && skill.prompt.contains("current_time"))
        );
        assert!(
            HUBBOT_BUILTIN_SKILLS
                .iter()
                .any(|skill| skill.id == "delegation_boundary"
                    && skill.prompt.contains("제가 바로 진행할까요?"))
        );
        assert!(HUBBOT_BUILTIN_SKILLS.iter().any(|skill| {
            skill.id == "delegation_boundary"
                && skill.prompt.contains("대화형 확인 필요 턴에만 적용")
                && skill
                    .prompt
                    .contains("백그라운드 봇 보고 통합 분석에는 붙이지 않는다")
                && skill
                    .prompt
                    .contains("선행 조사/확인 단계와 후행 제작/실행 단계가 의존 관계일 때")
                && skill.prompt.contains(
                    "선행 결과 확정 전에 후행 봇에게 일괄 발송하거나 사전 일정을 등록하지 않는다",
                )
        }));
        assert!(
            HUBBOT_BUILTIN_SKILLS
                .iter()
                .any(|skill| skill.id == "proactive_followthrough"
                    && skill.prompt.contains("재계산한다"))
        );
        let proactive = HUBBOT_BUILTIN_SKILLS
            .iter()
            .find(|skill| skill.id == "proactive_synthesis")
            .expect("proactive_synthesis skill");
        assert!(proactive.prompt.contains("자동 상속"));
        assert!(proactive.prompt.contains("읽기 확인·교차검증은 한 턴"));
        assert!(proactive.prompt.contains("'응'"));
        assert!(proactive.prompt.contains("승인 전 외부 변경은 금지"));
        assert_eq!(proactive.prompt.lines().count(), 3);
        let problem_solving = HUBBOT_BUILTIN_SKILLS
            .iter()
            .find(|skill| skill.id == "problem_solving")
            .expect("problem_solving skill");
        assert!(problem_solving.prompt.contains("갭 정의"));
        assert!(
            problem_solving
                .prompt
                .contains("하늘(사실)/비(해석)/우산(행동)")
        );
        assert!(problem_solving.prompt.contains("MECE"));
        assert!(problem_solving.prompt.contains("2×2"));
        assert!(problem_solving.prompt.contains("Quick Win"));
    }

    #[test]
    fn empty_enabled_list_defaults_to_all_thirteen_within_budget() {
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
