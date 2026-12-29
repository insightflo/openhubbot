# peers-tinyasr

Speech to text on the hub's own computer, with [tinyasr](https://github.com/dkaraush/tinyasr).
The hub (`broker/tinyasr.ts`) runs it once per recording: a 16 kHz mono 16-bit WAV on stdin, one line of JSON on stdout.
Nothing is sent anywhere, and no memory is used between recordings.

```bash
cargo build --release --locked        # target/release/peers-tinyasr: the hub finds it here

ffmpeg -i voice.m4a -ar 16000 -ac 1 -f wav - | target/release/peers-tinyasr transcribe --models DIR --lang ko
# {"ok":true,"text":"…","language":"ko","audio_ms":4310,"took_ms":521}
```

| Hub setting | Meaning |
| :--- | :--- |
| `PEERS_TINYASR_BIN` | Where the program is, if not in this folder, in `bin/` of the hub, or on `PATH` |
| `PEERS_TINYASR_MODEL_DIR` | Where the models are kept (default: a `tinyasr-…` folder beside the hub database) |

The hub downloads the models it needs from a fixed upstream commit and checks their SHA-256: Korean, about 40 MB; Korean and English with automatic choice, about 77 MB.

Tests: `cargo test`. With the real models: `PEERS_TINYASR_MODELS=DIR cargo test --release`.

## License

This folder is **GPL-3.0-or-later** ([LICENSE](./LICENSE)), because the program links tinyasr. The rest of the repository keeps its own license: it only starts this program as a separate process. The commercial license of peers-bridge does not cover tinyasr or its models.

- tinyasr and its models: GPL-3.0-or-later, https://github.com/dkaraush/tinyasr
- The models were trained mainly on [YODAS v3](https://huggingface.co/datasets/espnet/yodas3) (ESPnet), [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)
- Voice activity detection: [Silero VAD](https://github.com/snakers4/silero-vad), MIT License
