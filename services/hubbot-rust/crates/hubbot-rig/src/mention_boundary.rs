pub fn is_mention_boundary(text: &str, byte_idx: usize) -> bool {
    if byte_idx >= text.len() || !text.is_char_boundary(byte_idx) {
        return false;
    }
    if text.as_bytes()[byte_idx] != b'@' {
        return false;
    }
    if byte_idx == 0 {
        return true;
    }

    let Some(previous) = text[..byte_idx].chars().next_back() else {
        return false;
    };
    if previous == '@' || is_handle_continuation(previous) {
        return false;
    }

    !is_within_url(text, byte_idx)
}

pub fn extract_mentions(text: &str) -> Vec<String> {
    let mut mentions = Vec::new();

    for (byte_idx, ch) in text.char_indices() {
        if ch != '@' || !is_mention_boundary(text, byte_idx) {
            continue;
        }

        let handle_start = byte_idx + 1;
        let mut handle_end = handle_start;
        for (relative_idx, c) in text[handle_start..].char_indices() {
            let valid = if handle_end == handle_start {
                is_handle_start(c)
            } else {
                is_handle_continuation(c)
            };
            if !valid {
                break;
            }
            handle_end = handle_start + relative_idx + c.len_utf8();
        }

        while handle_end > handle_start {
            let Some(tail) = text[handle_start..handle_end].chars().next_back() else {
                break;
            };
            if matches!(tail, '.' | '-') {
                handle_end -= tail.len_utf8();
            } else {
                break;
            }
        }

        if handle_end > handle_start {
            mentions.push(text[byte_idx..handle_end].to_string());
        }
    }

    mentions
}

fn is_handle_start(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

fn is_handle_continuation(c: char) -> bool {
    is_handle_start(c) || matches!(c, '-' | '.')
}

fn is_within_url(text: &str, byte_idx: usize) -> bool {
    let mut token_start = 0;
    for (idx, c) in text[..byte_idx].char_indices() {
        if c.is_whitespace() {
            token_start = idx + c.len_utf8();
        }
    }

    let prefix = &text[token_start..byte_idx];
    if prefix.is_empty() {
        return false;
    }
    if prefix.contains("://") {
        return true;
    }
    if prefix.to_ascii_lowercase().contains("www.") {
        return true;
    }

    let Some(slash_idx) = prefix.rfind('/') else {
        return false;
    };
    let before_slash = &prefix[..slash_idx];
    let host_part = before_slash.split('/').next().unwrap_or_default();
    let host_part =
        host_part.trim_start_matches(|c| matches!(c, '(' | '[' | '{' | '<' | '"' | '\''));
    let host = host_part
        .split_once(':')
        .map_or(host_part, |(host, _)| host);
    looks_like_domain(host)
}

fn looks_like_domain(host: &str) -> bool {
    let host = host.trim_end_matches('.');
    if host.eq_ignore_ascii_case("localhost") {
        return true;
    }
    if !host.contains('.') {
        return false;
    }

    host.split('.').all(|label| {
        !label.is_empty()
            && !label.starts_with('-')
            && !label.ends_with('-')
            && label.chars().all(|c| c.is_alphanumeric() || c == '-')
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(text: &str) -> usize {
        text.find('@').expect("test text must contain @")
    }

    #[test]
    fn mention_boundary_accepts_start_whitespace_and_opening_punctuation() {
        for (text, expected_idx) in [
            ("@허브봇", 0),
            (" @muse0", 1),
            ("\n@원대표", 1),
            ("(@Grok-Bot)", 1),
            ("\"@허브봇\"", 1),
        ] {
            assert_eq!(at(text), expected_idx, "{text}");
            assert!(is_mention_boundary(text, expected_idx), "{text}");
        }
    }

    #[test]
    fn mention_boundary_rejects_mid_word_email_and_double_at() {
        for text in ["user@bot.com", "foo@bar", "사용자@허브봇", "bot_@muse0"] {
            assert!(!is_mention_boundary(text, at(text)), "{text}");
            assert_eq!(extract_mentions(text), Vec::<String>::new(), "{text}");
        }

        let double_at = "@@muse0";
        assert!(!is_mention_boundary(double_at, 1));
        assert_eq!(extract_mentions(double_at), Vec::<String>::new());
    }

    #[test]
    fn mention_boundary_rejects_non_at_and_non_char_boundary_positions() {
        let text = "가@허브봇";
        let at_idx = at(text);
        assert!(!is_mention_boundary(text, at_idx - 1));
        assert!(!is_mention_boundary(text, at_idx + 1));
        assert!(!is_mention_boundary(text, text.len()));
        assert!(!is_mention_boundary("abc", 0));
    }

    #[test]
    fn extract_mentions_matches_korean_and_ascii_handles() {
        let text = "@허브봇 확인 후 @muse0 와 @원대표, then @Grok-Bot.";
        assert_eq!(
            extract_mentions(text),
            vec!["@허브봇", "@muse0", "@원대표", "@Grok-Bot"]
        );
    }

    #[test]
    fn extract_mentions_stops_at_punctuation_and_trims_sentence_separators() {
        assert_eq!(extract_mentions("@muse0, 검토"), vec!["@muse0"]);
        assert_eq!(extract_mentions("(@Grok-Bot)."), vec!["@Grok-Bot"]);
        assert_eq!(extract_mentions("@원대표!"), vec!["@원대표"]);
        assert_eq!(extract_mentions("@bot-"), vec!["@bot"]);
    }

    #[test]
    fn extract_mentions_ignores_email_addresses() {
        for text in [
            "user@bot.com",
            "first.last@example.co.kr",
            "한글사용자@허브봇.kr",
            "mail me at user@bot.com or ping @muse0",
        ] {
            let mentions = extract_mentions(text);
            assert!(!mentions.iter().any(|m| m.contains("bot.com")), "{text}");
        }
        assert_eq!(
            extract_mentions("mail me at user@bot.com or ping @muse0"),
            vec!["@muse0"]
        );
    }

    #[test]
    fn extract_mentions_ignores_urls() {
        for text in [
            "https://example.com/@muse0",
            "http://example.com/path/@원대표",
            "https://user@example.com",
            "www.example.com/@Grok-Bot",
            "example.com/@허브봇",
            "localhost:8080/@muse0",
        ] {
            assert_eq!(extract_mentions(text), Vec::<String>::new(), "{text}");
            assert!(!is_mention_boundary(text, at(text)), "{text}");
        }
    }

    #[test]
    fn extract_mentions_allows_mentions_after_urls_when_separated() {
        assert_eq!(
            extract_mentions("https://example.com/path @muse0"),
            vec!["@muse0"]
        );
    }

    #[test]
    fn extract_mentions_supports_multiple_mentions_in_order() {
        assert_eq!(
            extract_mentions("@muse0 @허브봇 @원대표 @Grok-Bot"),
            vec!["@muse0", "@허브봇", "@원대표", "@Grok-Bot"]
        );
    }

    #[test]
    fn extract_mentions_preserves_repeat_occurrences() {
        assert_eq!(
            extract_mentions("@muse0 then @muse0 again"),
            vec!["@muse0", "@muse0"]
        );
    }

    #[test]
    fn extract_mentions_rejects_empty_or_sigil_only_text() {
        for text in ["", "@", "@!", "hello", "@-bot", "@.bot"] {
            assert_eq!(extract_mentions(text), Vec::<String>::new(), "{text}");
        }
    }

    #[test]
    fn unicode_handles_use_full_characters_not_bytes() {
        let text = "앞 @허브봇 뒤";
        let byte_idx = at(text);
        assert!(is_mention_boundary(text, byte_idx));
        assert_eq!(extract_mentions(text), vec!["@허브봇"]);
    }
}
