//! Reads the one audio format the hub hands over: 16 kHz mono 16-bit PCM WAV.

/// Samples in [-1, 1], or why the file can't be used.
pub fn samples(bytes: &[u8]) -> Result<Vec<f32>, String> {
    if bytes.len() < 12 || &bytes[..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("not a WAV file".into());
    }
    let mut at = 12;
    let mut format_ok = false;
    while let Some(header) = bytes.get(at..at + 8) {
        let size = u32::from_le_bytes([header[4], header[5], header[6], header[7]]) as usize;
        let start = at + 8;
        // A WAV written to a pipe can claim more than it holds: take what is there.
        let end = start.saturating_add(size).min(bytes.len());
        let body = &bytes[start..end];
        match &header[..4] {
            b"fmt " => {
                if body.len() < 16 {
                    return Err("broken WAV header".into());
                }
                let u16_at = |i: usize| u16::from_le_bytes([body[i], body[i + 1]]);
                let rate = u32::from_le_bytes([body[4], body[5], body[6], body[7]]);
                let (tag, channels, bits) = (u16_at(0), u16_at(2), u16_at(14));
                if !(tag == 1 || tag == 0xFFFE) || channels != 1 || rate != tinyasr::SAMPLE_RATE || bits != 16 {
                    return Err(format!(
                        "expected 16 kHz mono 16-bit PCM, got {rate} Hz, {channels} channel(s), {bits} bit"
                    ));
                }
                format_ok = true;
            }
            b"data" => {
                if !format_ok {
                    return Err("broken WAV: data before its format".into());
                }
                let (pcm, _) = body.as_chunks::<2>();
                return Ok(pcm
                    .iter()
                    .map(|s| f32::from(i16::from_le_bytes(*s)) / 32768.0)
                    .collect());
            }
            _ => {}
        }
        // Chunks are padded to an even length.
        at = end + (size & 1);
    }
    Err("WAV without audio data".into())
}

#[cfg(test)]
pub fn write(rate: u32, channels: u16, pcm: &[i16]) -> Vec<u8> {
    let data: Vec<u8> = pcm.iter().flat_map(|s| s.to_le_bytes()).collect();
    let mut out = b"RIFF".to_vec();
    out.extend((36 + data.len() as u32).to_le_bytes());
    out.extend(b"WAVEfmt ");
    out.extend(16u32.to_le_bytes());
    out.extend(1u16.to_le_bytes());
    out.extend(channels.to_le_bytes());
    out.extend(rate.to_le_bytes());
    out.extend((rate * u32::from(channels) * 2).to_le_bytes());
    out.extend((channels * 2).to_le_bytes());
    out.extend(16u16.to_le_bytes());
    out.extend(b"data");
    out.extend((data.len() as u32).to_le_bytes());
    out.extend(data);
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_16k_mono() {
        assert_eq!(
            samples(&write(16_000, 1, &[0, 16_384, -32_768])).unwrap(),
            [0.0, 0.5, -1.0]
        );
    }

    #[test]
    fn skips_other_chunks_and_survives_a_cut_or_overlong_file() {
        let plain = write(16_000, 1, &[1, 2, 3]);
        let mut listed = plain[..36].to_vec();
        listed.extend(b"LIST\x03\0\0\0abc\0");
        listed.extend(&plain[36..]);
        assert_eq!(samples(&listed).unwrap().len(), 3);
        // ffmpeg writes 0xFFFFFFFF as the size when it can't seek back
        let mut piped = plain.clone();
        piped[40..44].copy_from_slice(&u32::MAX.to_le_bytes());
        assert_eq!(samples(&piped).unwrap().len(), 3);
        for cut in 0..plain.len() {
            let _ = samples(&plain[..cut]);
        }
    }

    #[test]
    fn says_what_is_wrong() {
        assert!(samples(b"OggS").unwrap_err().contains("not a WAV"));
        assert!(samples(&write(44_100, 1, &[0])).unwrap_err().contains("44100 Hz"));
        assert!(samples(&write(16_000, 2, &[0, 0])).unwrap_err().contains("2 channel"));
    }
}
