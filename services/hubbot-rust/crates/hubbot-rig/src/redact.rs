use std::sync::{Mutex, MutexGuard};

/// Deterministic regex-free secret redactor.
///
/// Numbering follows first-seen secret order. Pattern-discovered secrets are
/// registered in the same sequence as explicitly supplied API keys and OAuth
/// tokens, so repeated redactions are stable and idempotent.
#[derive(Debug, Default)]
pub struct SecretRedactor {
    secrets: Mutex<Vec<String>>,
}

impl SecretRedactor {
    /// Create a redactor preloaded with known secret values.
    pub fn new<I, S>(secrets: I) -> Self
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        let redactor = Self::default();
        for secret in secrets {
            redactor.add_secret(secret.into());
        }
        redactor
    }

    /// Register one secret. Empty and duplicate values are ignored.
    pub fn add_secret(&self, secret: impl Into<String>) -> bool {
        let secret = secret.into();
        if secret.trim().is_empty() {
            return false;
        }
        let mut secrets = self.secrets();
        if secrets.iter().any(|existing| existing == &secret) {
            return false;
        }
        secrets.push(secret);
        true
    }

    /// Redact known secrets and common token shapes without regular
    /// expressions. The scan is byte-oriented but only replaces ASCII token
    /// spans, so surrounding UTF-8 text is preserved byte-for-byte.
    pub fn redact(&self, input: &str) -> String {
        for discovered in discover_pattern_secrets(input) {
            self.add_secret(discovered);
        }
        let mut pairs = self
            .secrets()
            .clone()
            .into_iter()
            .enumerate()
            .collect::<Vec<_>>();
        pairs.sort_by(|(left_index, left), (right_index, right)| {
            right
                .len()
                .cmp(&left.len())
                .then_with(|| left_index.cmp(right_index))
        });
        let mut output = input.to_owned();
        for (index, secret) in pairs {
            let placeholder = format!("‹SECRET_{}›", index + 1);
            output = output.replace(&secret, &placeholder);
        }
        output
    }

    /// Return the number of distinct registered secrets.
    pub fn len(&self) -> usize {
        self.secrets().len()
    }

    /// Whether no secrets are registered.
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    fn secrets(&self) -> MutexGuard<'_, Vec<String>> {
        self.secrets
            .lock()
            .unwrap_or_else(|error| error.into_inner())
    }
}

fn discover_pattern_secrets(input: &str) -> Vec<String> {
    let bytes = input.as_bytes();
    let mut found = Vec::new();
    let mut index = 0;
    while index < bytes.len() {
        if is_ascii_word_boundary(bytes, index) {
            if starts_with_case_insensitive(bytes, index, b"bearer") {
                let mut token_start = index + b"bearer".len();
                if token_start < bytes.len() && bytes[token_start].is_ascii_whitespace() {
                    while token_start < bytes.len() && bytes[token_start].is_ascii_whitespace() {
                        token_start += 1;
                    }
                    let token_end = scan_token(bytes, token_start);
                    if token_end.saturating_sub(token_start) >= 8 {
                        push_unique(&mut found, &input[token_start..token_end]);
                    }
                }
            }
            if bytes[index..].starts_with(b"sk-") {
                let end = scan_token(bytes, index);
                if end.saturating_sub(index + 3) >= 8 {
                    push_unique(&mut found, &input[index..end]);
                }
                index = end.max(index + 1);
                continue;
            }
            if bytes[index..].starts_with(b"AIza") {
                let end = scan_token(bytes, index);
                if end.saturating_sub(index + 4) >= 8 {
                    push_unique(&mut found, &input[index..end]);
                }
                index = end.max(index + 1);
                continue;
            }
        }
        index += 1;
    }
    found
}

fn scan_token(bytes: &[u8], start: usize) -> usize {
    let mut end = start;
    while end < bytes.len() && is_secret_token_byte(bytes[end]) {
        end += 1;
    }
    end
}

fn is_secret_token_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'_' | b'.')
}

fn is_ascii_word_boundary(bytes: &[u8], index: usize) -> bool {
    index == 0 || !bytes[index - 1].is_ascii_alphanumeric()
}

fn starts_with_case_insensitive(bytes: &[u8], index: usize, needle: &[u8]) -> bool {
    bytes
        .get(index..index + needle.len())
        .is_some_and(|slice| slice.eq_ignore_ascii_case(needle))
}

fn push_unique(found: &mut Vec<String>, value: &str) {
    if !value.is_empty() && !found.iter().any(|existing| existing == value) {
        found.push(value.to_owned());
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use thiserror::Error;

    #[test]
    fn distinct_secrets_get_stable_numbering() {
        let redactor = SecretRedactor::new(["api-key-one", "oauth-two"]);
        let masked = redactor.redact("api-key-one then oauth-two then api-key-one");
        assert_eq!(masked, "‹SECRET_1› then ‹SECRET_2› then ‹SECRET_1›");
    }

    #[test]
    fn masking_is_idempotent() {
        let redactor = SecretRedactor::new(["token-value"]);
        let once = redactor.redact("before token-value after");
        let twice = redactor.redact(&once);
        assert_eq!(once, "before ‹SECRET_1› after");
        assert_eq!(twice, once);
    }

    #[test]
    fn regex_free_patterns_are_scrubbed() {
        let redactor = SecretRedactor::default();
        let masked = redactor
            .redact("Bearer abcdefgh12345678 and sk-abcdefgh12345678 plus AIzaabcdefgh12345678");
        assert!(!masked.contains("abcdefgh12345678"));
        assert!(masked.contains("Bearer ‹SECRET_1›"));
        assert!(masked.contains("‹SECRET_2›"));
        assert!(masked.contains("‹SECRET_3›"));
    }

    #[test]
    fn overlapping_secrets_prefer_longest_match_without_renumbering() {
        let redactor = SecretRedactor::new(["abc", "abcdef"]);
        assert_eq!(redactor.redact("abcdef abc"), "‹SECRET_2› ‹SECRET_1›");
    }

    #[derive(Debug, Error)]
    #[error("provider failed while using {0}")]
    struct TestError(String);

    #[test]
    fn error_strings_do_not_leak_secret_material() {
        let secret = "sk-supersecretvalue123";
        let redactor = SecretRedactor::new([secret]);
        let error = TestError(secret.to_owned());
        let rendered = redactor.redact(&error.to_string());
        assert!(!rendered.contains(secret));
        assert!(rendered.contains("‹SECRET_1›"));
    }

    #[test]
    fn non_secret_utf8_text_is_preserved() {
        let redactor = SecretRedactor::new(["secret"]);
        assert_eq!(
            redactor.redact("안녕하세요 secret 감사합니다"),
            "안녕하세요 ‹SECRET_1› 감사합니다"
        );
    }
}
