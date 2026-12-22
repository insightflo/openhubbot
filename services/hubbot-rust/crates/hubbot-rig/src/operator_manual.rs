//! Shipped, portable self-operator manual for OpenHubBot.
//!
//! Every topic is embedded in the binary so HubBot can answer questions about
//! its own setup, connection, and operation without external files or
//! network access. Content must stay portable (no personal paths, hosts, or
//! tokens) and short enough to avoid the tool-output spill/truncation path.

/// Canonical topic slugs accepted by [`lookup_operator_manual`].
pub const OPERATOR_MANUAL_TOPICS: &[&str] = &[
    "overview",
    "herdr",
    "cli",
    "openbot",
    "acp",
    "service",
    "env_and_state",
    "troubleshooting",
];

const OVERVIEW: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · overview]
OpenHubBot은 허브(브로커)와 피어(에이전트 봇·호스트·사람)로 구성됩니다. 이 매뉴얼은 허브봇이 제품 자체의 설정·연결·운영 질문에 직접 답하도록 내장된 문서입니다.
주제(read_operator_manual의 topic): overview, herdr, cli, openbot, acp, service, env_and_state, troubleshooting.

핵심 도구:
- list_peers, fleet_health_audit는 기본 Core 도구로 항상 사용할 수 있습니다.
- list_host_capabilities, register_host_agent, add_host_cli_bot는 Extended 도구이며 기본 비활성입니다. 도구가 활성화된 경우(HUBBOT_EXTENDED_TOOLS=1) 또는 대시보드에서 확인·등록하세요.
- 연결 방식: Herdr(--herdr), CLI/헤드리스(--cli, --headless), OpenBot(--openbot), ACP(--acp), OpenAI 호환 서비스(--service).

공통 규칙:
- 토큰·비밀값은 결과·로그에 남기지 않습니다. env 파일은 chmod 600으로 보호합니다.
- 명령 예시의 <hub-url>·<token>·<env-file>은 실제 값으로 치환해 안내합니다.

로컬 환경 확인 체크리스트:
1) 먼저 list_peers와 fleet_health_audit로 허브에 보이는 피어·호스트 상태를 확인합니다.
2) 허브가 볼 수 없는 로컬 사실만 1~3개 짧게 질문합니다: OS/셸, 설치된 CLI 또는 살아있는 Herdr 터미널, 기존 호스트에 추가할지 별도 프로세스로 띄울지, 대상 cwd.
3) 확인 후에만 사용자 환경에 맞는 복사-실행 명령을 제시합니다."#;

const HERDR: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · herdr]
Herdr Bridge는 이미 Herdr(hc)가 관리하는 살아있는 터미널 세션에 허브를 붙여 메시지를 전달하는 방식입니다.

설정 파일(<herdr.json>) 스키마:
{
  "host_name": "Dev-Host",
  "sessions": [
    { "alias": "Claude-Web", "terminal": "web-app", "cli": "claude", "cwd": "/path/to/repo" }
  ]
}
- sessions[].terminal은 hc ls로 확인한 실제 터미널 주소와 일치해야 합니다.
- sessions[].cli: claude|codex|agy|pi|gemini|opencode|grok|auto|custom.

실행:
  peers connect --herdr --config <herdr.json> --env-file <env-file>
  peers connect --herdr --config <herdr.json> --name Dev-Host --state-dir <state-dir>
자주 쓰는 플래그: --host-name, --host-summary, --hc-bin, --busy-policy (queue|reject), --coalesce-sec, --queue-ack, --attachments-dir, --status-sync-sec.

상태 디렉터리:
- 기본값은 ~/.peers-bridge/herdr-state 입니다.
- 두 번째 별도 Herdr 브리지 프로세스를 띄울 때는 반드시 서로 다른 --state-dir와 겹치지 않는 host_name/terminal을 사용하세요. 가능하면 기존 호스트 설정에 세션 항목을 추가하고 브리지 서비스를 재시작하는 편이 낫습니다.

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 현재 호스트·터미널 피어 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: OS/셸, hc ls에 보이는 살아있는 터미널, 기존 호스트에 세션 추가인지 별도 프로세스인지, 대상 cwd.
3) 확인 결과에 맞는 설정 JSON과 실행 명령만 제시합니다."#;

const CLI: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · cli]
CLI 브리지는 로컬 코딩 CLI를 허브 봇으로 연결합니다.

단일 봇:
  peers connect --cli <cli> --name <label> --cwd <dir> --env-file <env-file>
  peers connect --headless <cli> --name <label> --cwd <dir> --env-file <env-file>
지원 CLI: claude, codex, agy, pi, gemini, opencode, grok, auto, custom.
사용자 정의 명령: --headless custom --headless-cmd '<bin> [args]' (또는 --cli-cmd). {prompt} 자리표시자를 지원합니다.
자주 쓰는 플래그: --model, --persona, --system-prompt, --auto-approve, --cli-timeout, --poll-interval, --heartbeat-interval, --setup-mcp, --setup-mcp-only.

멀티 봇 호스트(cli-bots.json):
{
  "host_name": "CLI-Host",
  "bots": [
    { "alias": "Claude-Lead", "cli": "claude", "cwd": "/path/to/repo", "model": "", "persona": "", "auto_approve": false }
  ]
}
  peers connect --cli auto --config <cli-bots.json> --env-file <env-file>
- 주의: auto_approve: true는 CLI 권한 확인 프롬프트를 건너뜁니다. 신뢰하는 작업 디렉터리에서만 명시적으로 켜세요.

MCP 등록:
  peers setup-mcp --cli <cli> --name <label> --env-file <env-file>

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 현재 등록된 봇·호스트 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: OS/셸, 설치된 CLI, 기존 호스트에 봇 추가인지 새 호스트인지, 대상 cwd.
3) 확인 후 실행할 복사-실행 명령을 제시합니다."#;

const OPENBOT: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · openbot]
OpenBot 브리지는 한 머신의 OpenBot 에이전트들을 허브 피어로 연결합니다.

실행:
  peers connect --openbot --name <host-label> --env-file <env-file>
  peers connect --openbot --config <openbot.json> --env-file <env-file>
  peers connect --openbot --agents agent-a,agent-b --name <host-label>
호스트 설정(openbot.json) 스키마:
{
  "host_name": "OpenBot-Host",
  "host_summary": "Local OpenBot machine",
  "agents": [
    { "alias": "Ops-Agent", "agent": "agent-a", "summary": "운영 담당" }
  ]
}
- --openbot-url로 OpenBot API URL을 덮어쓸 수 있습니다.
- 호스트는 openbot-host로, 각 에이전트는 별도 openbot 피어로 등록됩니다.

호스트 측 프로비저닝(미등록 에이전트·CLI 봇 추가):
- list_host_capabilities, register_host_agent, add_host_cli_bot는 Extended 도구이며 기본 비활성입니다.
- 사용하려면 HUBBOT_EXTENDED_TOOLS=1로 활성화하거나 대시보드에서 등록하세요.

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 현재 호스트·에이전트 피어 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: OS/셸, OpenBot 설치·실행 여부, 기존 호스트 재사용인지 새 호스트인지, 대상 에이전트나 cwd.
3) 확인 후 설정 JSON과 실행 명령만 제시합니다."#;

const ACP: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · acp]
ACP(Agent Client Protocol) 브리지는 표준 입출력으로 JSON-RPC 2.0 ACP 서버인 에이전트 프로세스와 지속적으로 연결합니다.

실행:
  peers connect --acp --acp-cmd <acp-executable> --name <label> --env-file <env-file>
  peers connect --acp --acp-cmd <acp-executable> --acp-args "<args>" --cwd <dir>
플래그: --acp-cmd(또는 PEERS_ACP_CMD, 필수), --acp-args(또는 PEERS_ACP_ARGS), --acp-timeout(기본 5m, PEERS_ACP_TIMEOUT), --acp-approval-relay(PEERS_ACP_APPROVAL_RELAY), --acp-approval-timeout(기본 5m, PEERS_ACP_APPROVAL_TIMEOUT).
- --acp-approval-relay는 ACP 권한 요청을 허브 승인 카드로 전달하며 시간 초과 시 안전하게 닫힙니다(fail-closed).
- --once로 한 번만 폴링해 실행할 수 있습니다.

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 현재 피어·호스트 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: OS/셸, ACP 실행 파일 경로·인자, 대상 cwd, 승인 릴레이 사용 여부.
3) 확인 후 복사-실행 명령을 제시합니다."#;

const SERVICE: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · service]
Service 모드는 OpenAI 호환 서비스 엔드포인트를 피어로 연결합니다.

실행:
  peers connect --service --endpoint <endpoint-url> --model <model> --api-key <api-key> --name <label> --env-file <env-file>
- --system-prompt로 시스템 프롬프트를 지정할 수 있습니다.
- --mode service로도 동일하게 동작합니다.
- --api-key와 토큰은 출력·로그에 남기지 말고 env 파일(chmod 600)에 보관하세요.

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 현재 피어 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: 서비스 엔드포인트 URL·모델명, 인증 방식, 기대 역할.
3) 확인 후 복사-실행 명령을 제시합니다."#;

const ENV_AND_STATE: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · env_and_state]
env 파일 탐색 순서:
1) --env-file 값
2) 환경변수 PEERS_ENV_FILE, PEERS_BRIDGE_ENV_FILE
3) ~/.peers-bridge/hub.env
4) ~/.config/peers-bridge/hub.env
5) ~/.peers-bridge/client.env
6) ./.env

주요 환경 변수(값을 출력·공유하지 마세요):
- CLAUDE_PEERS_BROKER_URL: 허브 주소 예: <hub-url>
- CLAUDE_PEERS_BROKER_AUTH (또는 CLAUDE_PEERS_HUB_TOKEN): 허브 인증 토큰
- CLAUDE_PEERS_NAME: 피어 표시 이름
- PEERS_STATE_DIR 또는 CLAUDE_PEERS_STATE_DIR: 로컬 상태 디렉터리

보안·격리:
- env 파일은 소유자만 읽도록 chmod 600으로 설정합니다. 예: chmod 600 ~/.peers-bridge/hub.env
- --state-dir로 프로세스마다 별도 상태 디렉터리를 지정하면 세션·피어 ID가 섞이지 않습니다.
- Herdr 기본 상태 디렉터리는 ~/.peers-bridge/herdr-state 입니다.

예시 env 파일:
CLAUDE_PEERS_BROKER_URL=<hub-url>
CLAUDE_PEERS_BROKER_AUTH=<token>
CLAUDE_PEERS_NAME=<label>

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 허브에 보이는 현재 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: OS/셸, 사용 중인 env 파일 경로, 기존 호스트 재사용 여부, 대상 cwd.
3) 확인 후에만 env 파일 예시와 명령을 제시합니다."#;

const TROUBLESHOOTING: &str = r#"[OpenHubBot 자가 운영 매뉴얼 · troubleshooting]
진단 순서:
1) peers doctor --env-file <env-file>로 허브 연결·인증·CLI 감지·바이너리 상태를 확인합니다. JSON이 필요하면 --json을 붙입니다.
2) 버전 불일치가 의심되면 peers self-update --check로 최신 버전을 조회하고, 필요하면 peers self-update로 설치합니다.
3) peers version으로 현재 바이너리 버전을 확인합니다.

자주 겪는 문제:
- 인증 실패: env 파일의 CLAUDE_PEERS_BROKER_AUTH(또는 CLAUDE_PEERS_HUB_TOKEN)와 <hub-url>을 확인합니다. 토큰은 출력하지 않습니다.
- 오프라인 호스트/터미널: list_peers와 fleet_health_audit로 상태를 확인하고, 브리지 프로세스·사용자 서비스(systemctl 또는 launchctl)와 로컬 CLI/Herdr 터미널이 살아있는지 확인합니다.
- 같은 머신에서 두 브리지가 충돌: 각 프로세스에 다른 --state-dir, 겹치지 않는 host_name/terminal을 사용합니다.
- 명령 플래그가 맞는지: peers help <command>로 해당 하위 명령 도움말을 확인합니다.

로컬 환경 확인 체크리스트:
1) list_peers와 fleet_health_audit로 허브 상태를 먼저 확인합니다.
2) 로컬에서만 알 수 있는 사실을 1~3개 확인합니다: OS/셸, 실행 중인 브리지 서비스, 사용 중인 CLI 또는 Herdr 터미널, 최근 변경 사항.
3) 확인 후 복사-실행 가능한 진단 명령을 제시합니다."#;

fn topic_body(topic: &str) -> &'static str {
    match topic {
        "herdr" => HERDR,
        "cli" => CLI,
        "openbot" => OPENBOT,
        "acp" => ACP,
        "service" => SERVICE,
        "env_and_state" => ENV_AND_STATE,
        "troubleshooting" => TROUBLESHOOTING,
        _ => OVERVIEW,
    }
}

/// Look up one operator manual topic with graceful fallback to `overview`.
///
/// Returns `(resolved_topic, message)`. Omitted, blank, or unknown topics fall
/// back to `overview`; unknown slugs are noted and every valid slug is listed
/// so the caller can retry with a canonical name.
pub fn lookup_operator_manual(topic: Option<&str>) -> (&'static str, String) {
    let requested = topic.map(str::trim).filter(|value| !value.is_empty());
    let normalized = requested.map(str::to_ascii_lowercase);
    if let Some(slug) = normalized.as_deref()
        && OPERATOR_MANUAL_TOPICS.contains(&slug)
    {
        return (topic_slug(slug), topic_body(slug).to_owned());
    }
    let valid = OPERATOR_MANUAL_TOPICS.join(", ");
    let mut message = match requested {
        Some(slug) => format!(
            "알 수 없는 운영 매뉴얼 주제 '{slug}'입니다. 사용 가능한 주제: {valid}. 기본 overview로 안내합니다.\n\n"
        ),
        None => format!(
            "운영 매뉴얼 주제가 비어 있어 기본 overview로 안내합니다. 사용 가능한 주제: {valid}.\n\n"
        ),
    };
    message.push_str(OVERVIEW);
    ("overview", message)
}

fn topic_slug(topic: &str) -> &'static str {
    match topic {
        "herdr" => "herdr",
        "cli" => "cli",
        "openbot" => "openbot",
        "acp" => "acp",
        "service" => "service",
        "env_and_state" => "env_and_state",
        "troubleshooting" => "troubleshooting",
        _ => "overview",
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::redact::SecretRedactor;

    fn all_manual_text() -> String {
        OPERATOR_MANUAL_TOPICS
            .iter()
            .map(|topic| lookup_operator_manual(Some(topic)).1)
            .collect::<Vec<_>>()
            .join("\n")
    }

    #[test]
    fn every_topic_is_non_empty_and_under_length_cap() {
        for topic in OPERATOR_MANUAL_TOPICS {
            let (resolved, message) = lookup_operator_manual(Some(topic));
            assert_eq!(resolved, *topic);
            assert!(
                !message.trim().is_empty(),
                "topic {topic} must not be empty"
            );
            // Mirror the real tool wrapper shape: "[read_operator_manual]\n{message}\n{data}".
            let data = format!(r#"{{"ok":true,"topic":"{resolved}"}}"#);
            let wrapped = format!("[read_operator_manual]\n{message}\n{data}");
            assert!(
                wrapped.chars().count() <= 3_500,
                "topic {topic} wrapped output must stay <= 3500 chars, got {}",
                wrapped.chars().count()
            );
            assert!(
                message.contains("로컬 환경 확인 체크리스트"),
                "topic {topic} must include the local-environment checklist"
            );
        }
    }

    #[test]
    fn unknown_and_empty_topics_fall_back_to_overview_listing_all_slugs() {
        for input in [None, Some(""), Some("   ")] {
            let (resolved, message) = lookup_operator_manual(input);
            assert_eq!(resolved, "overview");
            assert!(message.contains(OVERVIEW));
            for topic in OPERATOR_MANUAL_TOPICS {
                assert!(message.contains(topic), "fallback must list {topic}");
            }
        }
        let (resolved, message) = lookup_operator_manual(Some("bogus-topic"));
        assert_eq!(resolved, "overview");
        assert!(message.contains("bogus-topic"));
        for topic in OPERATOR_MANUAL_TOPICS {
            assert!(message.contains(topic), "fallback must list {topic}");
        }
    }

    #[test]
    fn manual_content_is_portable_and_free_of_personal_secrets() {
        let content = all_manual_text();
        for forbidden in [
            concat!("/Us", "ers/"),
            concat!("kw", "ak"),
            concat!("insight", "flo.si"),
            concat!("zc5", "pq1ot"),
            concat!("herdr-", "sessions.json"),
            concat!("CLAUDE_PEERS_ALLOW_", "SELF_UPDATE"),
        ] {
            assert!(
                !content.contains(forbidden),
                "manual must not contain forbidden token: {forbidden}"
            );
        }
    }

    #[test]
    fn redaction_keeps_env_var_names_and_hub_url_placeholder_intact() {
        for topic in OPERATOR_MANUAL_TOPICS {
            let (_, message) = lookup_operator_manual(Some(topic));
            let redactor = SecretRedactor::default();
            let redacted = redactor.redact(&message);
            assert_eq!(redacted, message, "topic {topic} must survive redaction");
        }
        let content = all_manual_text();
        for required in [
            "CLAUDE_PEERS_BROKER_URL",
            "CLAUDE_PEERS_BROKER_AUTH",
            "CLAUDE_PEERS_HUB_TOKEN",
            "PEERS_STATE_DIR",
            "<hub-url>",
        ] {
            assert!(content.contains(required), "manual must contain {required}");
        }
    }
}
