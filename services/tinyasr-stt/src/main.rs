//! Speech to text on this computer, with tinyasr.
//!
//! ```text
//! peers-tinyasr transcribe --models DIR --lang ko|en|multi [--threads N] < voice.wav
//! peers-tinyasr check      --models DIR
//! ```
//!
//! One run handles one recording and ends, so the models take no memory between
//! recordings and a crash stays in this process. The answer is one line of JSON
//! on stdout, also for errors (with a non-zero exit code).

mod wav;

use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::Instant;

use serde_json::{Value, json};

/// Languages offered, and the model file that has each. `multi` picks one of
/// these with tinylid.
const LANGUAGES: [(&str, &str); 2] = [("ko", "ko.tzf"), ("en", "en-ru-uk.tzf")];
const VAD: &str = "silero_vad.onnx";
const LANGUAGE_ID: &str = "tinylid.bin";
/// About 10 minutes of 16 kHz 16-bit audio.
const MAX_WAV_BYTES: u64 = 20 * 1024 * 1024;

struct Args {
    command: String,
    models: PathBuf,
    lang: String,
    threads: usize,
}

fn parse(argv: impl IntoIterator<Item = String>) -> Result<Args, String> {
    let mut argv = argv.into_iter();
    let command = argv.next().unwrap_or_default();
    if command != "transcribe" && command != "check" {
        return Err("usage: peers-tinyasr transcribe|check --models DIR [--lang ko|en|multi] [--threads N]".into());
    }
    let mut args = Args {
        command,
        models: PathBuf::new(),
        lang: "ko".into(),
        threads: 2,
    };
    while let Some(flag) = argv.next() {
        let value = argv.next().ok_or_else(|| format!("{flag} needs a value"))?;
        match flag.as_str() {
            "--models" => args.models = value.into(),
            "--lang" => args.lang = value.to_lowercase(),
            "--threads" => {
                args.threads = value
                    .parse()
                    .ok()
                    .filter(|n| (1..=16).contains(n))
                    .ok_or("--threads takes 1 to 16")?;
            }
            _ => return Err(format!("unknown option: {flag}")),
        }
    }
    if args.models.as_os_str().is_empty() {
        return Err("--models needs a folder".into());
    }
    Ok(args)
}

fn read(dir: &Path, name: &str) -> Result<Vec<u8>, String> {
    std::fs::read(dir.join(name)).map_err(|e| format!("{name}: {e}"))
}

/// The language to recognize in: the one asked for, or the likeliest one heard.
fn choose(args: &Args, pcm: &[f32], vad: &[u8]) -> Result<(&'static str, &'static str), String> {
    if let Some(found) = LANGUAGES.iter().find(|(code, _)| *code == args.lang) {
        return Ok(*found);
    }
    if args.lang != "multi" && args.lang != "auto" {
        return Err(format!("unsupported language: {}", args.lang));
    }
    let mut lid = tinyasr::lid::Model::from_bytes(&read(&args.models, LANGUAGE_ID)?)?;
    lid.set_vad(vad)?;
    let speech = lid.speech(pcm).unwrap_or_default();
    if speech.is_empty() {
        return Ok(LANGUAGES[0]);
    }
    let heard = lid.predict(&speech, tinyasr::lid::Mode::Fast);
    let likely = |code: &str| {
        lid.languages()
            .iter()
            .position(|l| l == code)
            .and_then(|i| heard.get(i).copied())
            .unwrap_or(0.0)
    };
    let mut best = LANGUAGES[0];
    for candidate in &LANGUAGES[1..] {
        if likely(candidate.0) > likely(best.0) {
            best = *candidate;
        }
    }
    Ok(best)
}

fn load(args: &Args, file: &str, vad: &[u8]) -> Result<tinyasr::Models, String> {
    let asr = read(&args.models, file)?;
    let mut models = tinyasr::Models::load(tinyasr::Files { asr: &asr, vad }).map_err(|e| format!("{file}: {e}"))?;
    models.set_threads(args.threads);
    Ok(models)
}

fn transcribe(args: &Args, wav: &[u8]) -> Result<Value, String> {
    let started = Instant::now();
    let pcm = wav::samples(wav)?;
    let vad = read(&args.models, VAD)?;
    let (lang, file) = choose(args, &pcm, &vad)?;
    let models = load(args, file, &vad)?;
    let mut text = String::new();
    for words in tinyasr::Transcription::new(&models, &pcm, &[lang], tinyasr::DEFAULT_BEAM) {
        for word in words {
            if !text.is_empty() && !word.join {
                text.push(' ');
            }
            text.push_str(&word.text);
        }
    }
    Ok(json!({
        "ok": true,
        "text": text.trim(),
        "language": lang,
        "audio_ms": pcm.len() as u64 * 1000 / u64::from(tinyasr::SAMPLE_RATE),
        "took_ms": started.elapsed().as_millis() as u64,
    }))
}

/// Loads every model that is installed, so a broken file shows up before
/// somebody speaks.
fn check(args: &Args) -> Result<Value, String> {
    let vad = read(&args.models, VAD)?;
    let mut languages = Vec::new();
    for (code, file) in LANGUAGES {
        if args.models.join(file).exists() {
            load(args, file, &vad)?;
            languages.push(code);
        }
    }
    if languages.is_empty() {
        return Err("no speech model installed".into());
    }
    Ok(json!({ "ok": true, "languages": languages, "tinyasr": tinyasr::version() }))
}

fn run() -> Result<Value, String> {
    let args = parse(std::env::args().skip(1))?;
    if args.command == "check" {
        return check(&args);
    }
    let mut wav = Vec::new();
    std::io::stdin()
        .take(MAX_WAV_BYTES + 1)
        .read_to_end(&mut wav)
        .map_err(|e| format!("stdin: {e}"))?;
    if wav.len() as u64 > MAX_WAV_BYTES {
        return Err("the recording is longer than 10 minutes".into());
    }
    transcribe(&args, &wav)
}

fn main() -> ExitCode {
    let (answer, code) = match run() {
        Ok(answer) => (answer, ExitCode::SUCCESS),
        Err(error) => (json!({ "ok": false, "error": error }), ExitCode::FAILURE),
    };
    let _ = writeln!(std::io::stdout(), "{answer}");
    code
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(line: &str) -> Result<Args, String> {
        parse(line.split_whitespace().map(String::from))
    }

    #[test]
    fn options() {
        let a = args("transcribe --models /m --lang KO --threads 4").unwrap();
        assert_eq!((a.models.to_str(), a.lang.as_str(), a.threads), (Some("/m"), "ko", 4));
        for bad in [
            "",
            "listen",
            "transcribe",
            "transcribe --models",
            "check --models /m --threads 0",
            "check --models /m --what x",
        ] {
            assert!(args(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn unknown_language_is_refused_before_any_model_is_read() {
        let a = args("transcribe --models /nowhere --lang ja").unwrap();
        assert!(choose(&a, &[], &[]).unwrap_err().contains("ja"));
    }

    /// With the real models: `PEERS_TINYASR_MODELS=DIR cargo test --release`.
    #[test]
    fn silence_gives_no_words() {
        let Ok(dir) = std::env::var("PEERS_TINYASR_MODELS") else {
            return;
        };
        let quiet = wav::write(16_000, 1, &vec![0; 32_000]);
        for lang in ["ko", "en", "multi"] {
            let answer = transcribe(
                &args(&format!("transcribe --models {dir} --lang {lang}")).unwrap(),
                &quiet,
            )
            .unwrap();
            assert_eq!(
                (answer["text"].as_str(), answer["audio_ms"].as_u64()),
                (Some(""), Some(2000)),
                "{lang}"
            );
        }
        assert_eq!(
            check(&args(&format!("check --models {dir}")).unwrap()).unwrap()["languages"],
            json!(["ko", "en"])
        );
    }
}
