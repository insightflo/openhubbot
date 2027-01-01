//! `bot_setup_guide`: which way one outside bot connects, asked of the hub.
//!
//! A person rarely knows a bot's type, so HubBot never asks for it. The hub
//! (`broker/bot_discovery.ts`, shared with the phone app) gives one text to
//! paste to the bot, reads the reply and answers with a single setup path.
//! This file only carries the question over and frames the answer: it holds no
//! rules of its own, registers nothing and never shows a token.

use super::{ActionExecutionResult, HubBotAction, broker_error, opt_string};
use crate::broker_client::BrokerClient;
use serde_json::{Map, Value, json};

const TOOL: &str = "bot_setup_guide";
/// (tool argument, field of the hub's answer form)
const YES_NO_FIELDS: [(&str, &str); 6] = [
    ("accepts_mcp_url", "mcp"),
    ("runs_commands", "cmd"),
    ("stays_on", "alwaysOn"),
    ("keeps_secrets", "secretStore"),
    ("runs_on_schedule", "scheduled"),
    ("runs_many_bots", "multiBot"),
];

pub(super) fn parse(args: &Value) -> Result<HubBotAction, String> {
    let mut answers = Map::new();
    if let Some(product) = opt_string(args, "product") {
        answers.insert("product".to_owned(), json!(product));
    }
    if let Some(place) = opt_string(args, "talks_in") {
        let place = place.trim().to_ascii_lowercase();
        if !["mobile", "web", "desktop", "terminal", "api", "unknown"].contains(&place.as_str()) {
            return Err(format!(
                "{TOOL}: talks_in must be mobile, web, desktop, terminal, api or unknown"
            ));
        }
        answers.insert("surface".to_owned(), json!(place));
    }
    for (arg, field) in YES_NO_FIELDS {
        // A model may send a bare boolean for a yes or no question.
        let value = match args.get(arg) {
            None | Some(Value::Null) => continue,
            Some(Value::Bool(yes)) => if *yes { "yes" } else { "no" }.to_owned(),
            Some(Value::String(text)) => text.trim().to_ascii_lowercase(),
            Some(_) => String::new(),
        };
        if value.is_empty() {
            continue;
        }
        if !["yes", "no", "unknown"].contains(&value.as_str()) {
            return Err(format!("{TOOL}: {arg} must be yes, no or unknown"));
        }
        answers.insert(field.to_owned(), json!(value));
    }
    Ok(HubBotAction::BotSetupGuide {
        bot_reply: opt_string(args, "bot_reply"),
        answers: Value::Object(answers),
        lang: opt_string(args, "lang"),
    })
}

/// What to do with the hub's answer, so the person gets one step and not a menu.
fn next_for_hubbot(found: &Value) -> &'static str {
    match found["state"].as_str().unwrap_or_default() {
        "ask" => {
            "first_text를 코드 블록에 한 글자도 바꾸지 말고 그대로 담아 주고, 연결할 봇에게 보낸 뒤 돌아온 답을 여기에 붙여넣어 달라고 한 문장으로 부탁한다. 봇 종류를 묻거나 종류 목록을 보여 주지 않는다."
        }
        "secret" => {
            "비밀값처럼 보이는 글이 있어 읽지 않았다고 알리고, 그 줄을 지운 답을 다시 달라고 한다. 그 값을 되풀이하지 않는다."
        }
        "unreadable" | "question" => {
            "questions의 첫 질문 하나만 쉬운 말로 묻는다. 답을 들으면 이미 아는 값과 함께 이 도구를 다시 부른다."
        }
        "unknown" => {
            "제품 이름을 묻는다. 그것도 모르면 앱이나 웹의 '봇 추가 > 직접 고르기'를 알려 준다."
        }
        _ => match found["guide"]["action"].as_str().unwrap_or_default() {
            "register" => {
                "이 길 하나만 안내한다. 같은 턴에 add_external_bot을 bot_kind=mcp와 guide의 alias·role·provider로 불러 확인 카드를 띄우고, 등록 뒤에는 그 봇의 연결 글을 봇 대화창에 붙여넣으라고 한다."
            }
            "run_command" => {
                "이 길 하나만 안내한다. steps에 code가 든 준비 단계가 있으면 그것부터 적는다. 연결 명령은 대화에 쓰지 않는다. 앱이나 웹의 '봇 추가'에서 봇의 답을 붙여넣거나 제품을 고르면 명령을 복사할 수 있다고 알려 준다. guide.credential이 hub_token이면 본인만 쓰는 컴퓨터에서만 실행하라고 덧붙인다. 등록은 그 명령이 하므로 add_external_bot을 부르지 않는다."
            }
            "connect_in_app" => {
                "이 길 하나만 안내한다. steps를 번호로 적고 code는 그대로 복사하게 코드로 적는다. 등록은 그 앱의 승인 화면이 하므로 add_external_bot을 부르지 않는다."
            }
            _ => "이 길 하나만 안내한다. API 키는 대화로 받지 않는다.",
        },
    }
}

pub(super) async fn execute(
    bot_reply: Option<&str>,
    answers: &Value,
    lang: Option<&str>,
    broker: &BrokerClient,
) -> ActionExecutionResult {
    let body = json!({
        "reply": bot_reply.unwrap_or_default(),
        "answers": answers,
        "lang": lang.unwrap_or("ko"),
    });
    match broker.bot_discovery(&body).await {
        Ok(found) => {
            let message = found["message"].as_str().unwrap_or_default().to_owned();
            let mut data = json!({
                "state": found["state"],
                "how_to_answer": next_for_hubbot(&found),
            });
            for key in ["first_text", "questions", "guide", "fields"] {
                let value = &found[key];
                let empty = value.is_null()
                    || value.as_str() == Some("")
                    || value.as_array().is_some_and(Vec::is_empty);
                if !empty {
                    data[key] = value.clone();
                }
            }
            ActionExecutionResult::success(message, data)
        }
        Err(failure) => broker_error("봇 연결 방법 찾기", failure),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn carries_what_the_person_said_and_refuses_the_rest() {
        let action = parse(&json!({
            "product": "Codex", "talks_in": "Terminal", "stays_on": true,
            "accepts_mcp_url": "no", "runs_commands": null, "lang": "en"
        }))
        .expect("valid");
        assert_eq!(
            action,
            HubBotAction::BotSetupGuide {
                bot_reply: None,
                answers: json!({"product": "Codex", "surface": "terminal", "alwaysOn": "yes", "mcp": "no"}),
                lang: Some("en".to_owned()),
            }
        );
        assert!(parse(&json!({"stays_on": "maybe"})).is_err());
        assert!(parse(&json!({"talks_in": "moon"})).is_err());
    }

    #[test]
    fn every_state_ends_in_one_thing_to_do() {
        let guide = |action: &str| json!({"state": "guide", "guide": {"action": action}});
        assert!(next_for_hubbot(&json!({"state": "ask"})).contains("first_text"));
        assert!(next_for_hubbot(&json!({"state": "question"})).contains("하나만"));
        assert!(next_for_hubbot(&guide("register")).contains("bot_kind=mcp"));
        // These two register themselves; a card would leave a second, dead bot behind.
        for action in ["run_command", "connect_in_app"] {
            assert!(next_for_hubbot(&guide(action)).contains("add_external_bot을 부르지 않는다"));
        }
    }
}
