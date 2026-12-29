# Third-Party Licenses

This repository (`peers-bridge`) is licensed under the [GNU Affero General Public License v3.0](./LICENSE) (`Copyright 2026 InsightFlo`). A separate commercial license is available from InsightFlo for use cases that AGPL copyleft does not fit.

Releases up to and including `v0.1.0` were published under the PolyForm Noncommercial License 1.0.0; `v0.2.0` and later are AGPL-3.0.

It includes modified portions of the following third-party open-source software, whose original copyright notices and license terms are preserved below.

## Upstream versions

Each new entry names the upstream commit it was taken from (see [CONTRIBUTING.md](./CONTRIBUTING.md#bringing-in-outside-code)). Entries made before that rule have no recorded commit. For those, the table gives only the commit in this repository where this file first listed the source, which is not proof of the upstream version.

| Source | Upstream commit or version | First listed here |
| :--- | :--- | :--- |
| claude-peers-mcp | not recorded | `8969b6b9` (2026-12-04) |
| OpenMausBot | not recorded | `cae7700d` (2026-12-11) |
| pstack, NeverStuck, MISTOLOGY, RRSI | not recorded | `36a1b227` (2026-12-12) |
| rig (`rig-core`, `rig-typesafeai`) | pinned in `services/hubbot-rust/Cargo.lock` | `81f2ebff` (2026-12-13) |
| OpenRustBot | not recorded | `aecefe14` (2026-12-18) |
| FreeHand | not recorded | `b3d7b512` (2026-12-18) |
| omega | not recorded | `4ac7f5c2` (2026-12-25) |
| Hermes Agent | `24cf7437c5652c4401921f499c85ab7f1842d52d` | this pull request (2026-12-28) |
| tinyasr (crate) | `0.1.0`, pinned in `services/tinyasr-stt/Cargo.lock` | 2026-12-29 |
| tinyasr (model files, downloaded by the hub) | `39021c5372df3d311c9968583c60331e03ab097b`, pinned in `broker/tinyasr.ts` | 2026-12-29 |

---

## claude-peers-mcp

- **Source**: https://github.com/louislva/claude-peers-mcp
- **Affected files**: `broker.remote-hub.ts` (derived from upstream `broker.ts` and type interfaces from `shared/types.ts`)
- **License**: MIT License

```text
MIT License

Copyright (c) 2026 Louis Arge

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## OpenMausBot

- **Source**: https://github.com/milind-soni/OpenMausBot
- **Affected files**: `hubbot_auth.ts` (dual-auth provider catalog, official-CLI subscription login/device-code parsing, and the original autonomous HubBot loop design — since moved to the Rust `peers-hubbot` sidecar — were design-inspired by OpenMausBot)
- **License**: Apache License 2.0

```text
Copyright (c) 2026 OpenMausBot contributors

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

Only the official vendor CLI login flows are used (`codex login --device-auth`,
`claude auth login`, `grok login --device-auth`); no browser cookies or
proprietary OAuth intermediates are scraped.

---

## Built-in HubBot 5-Skill Operating Pack

`hubbot_skills.ts` is a clean-room TypeScript implementation of operating
disciplines whose concepts and principles are published by the following
permissively licensed projects. No upstream source file is copied verbatim;
the attribution below records the design lineage as required by each license.

### pstack — MIT License

- **Source**: https://github.com/cursor/plugins/tree/main/pstack
- **Affected files**: `hubbot_skills.ts` (pstack quality/parallel-execution discipline: root-cause first, blast-radius awareness, explicit verification criteria, concision, reversible work without blocking on a human, lessons encoded in structure)
- **License**: MIT License

```text
MIT License

Copyright (c) pstack contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### NeverStuck — MIT License

- **Source**: https://github.com/chldbwnstm/NeverStuck
- **Affected files**: `hubbot_skills.ts` (`diagnoseStuckTarget`: stuck-loop escape protocol — shared assumption, competing hypotheses, banned blind knob-tuning, one falsifiable experiment)
- **License**: MIT License

```text
MIT License

Copyright (c) chldbwnstm/NeverStuck contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### MISTOLOGY — Apache License 2.0

- **Source**: https://github.com/chldbwnstm/mistology
- **Affected files**: `hubbot_skills.ts` (`buildMistologyPreflight`, `supersedeMemory`, verified-only memory columns and `Avoid` isolation semantics)
- **License**: Apache License 2.0

```text
Copyright (c) chldbwnstm/mistology contributors

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

### RRSI — Apache License 2.0

- **Source**: https://github.com/google-research/rrsi
- **Affected files**: `hubbot_skills.ts` (`proposeEvolution`, `decideEvolution`, `hubbot_evolutions` guards: edit budget, SHA-256 tried-set dedupe, critic safety/leakage screen, prune tracking)
- **License**: Apache License 2.0

```text
Copyright (c) Google Research — RRSI contributors

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

### Dreaming

- **Source**: clean-room implementation in this repository (`hubbot_skills.ts`, `runDreamCycle`)
- **License**: AGPL-3.0 (same as this project)

---

## dr-jun/OpenRustBot — MIT License

- **Source**: https://github.com/dr-jun/OpenRustBot
- **Affected files**: `services/hubbot-rust/crates/hubbot-rig/src/approval_policy.rs`, `services/hubbot-rust/crates/hubbot-rig/src/mention_boundary.rs` — pattern-informed Rust implementations of the `rust/approval-mode-rs` tiered approval concept and the `rust/mention-boundary-rs` Unicode mention-boundary concept; no upstream source file is copied verbatim.
- **License**: MIT License

```text
MIT License

Copyright (c) 2026 Seong-Jun Kang

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 0xPlaygrounds rig — MIT License

- **Source**: https://github.com/0xPlaygrounds/rig
- **Crates**: `rig-core`, `rig-typesafeai`
- **Affected files**: `services/hubbot-rust/` — direct use of the MIT-licensed `rig-core`/`rig-typesafeai` crates, plus a clean-room Tokio adaptation of the published rig Subagents & Reports orchestration pattern for HubBot background work.
- **License**: MIT License

```text
Copyright (c) 2024, Playgrounds Analytics Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

---

## microsoft/FreeHand — MIT License (design reference)

- Upstream: https://github.com/microsoft/FreeHand
- Used for: FreeHand-inspired transient runtime-turn meter design in `services/hubbot-rust/crates/hubbot-rig/src/engine.rs` and its one-line prompt explanation in `guidelines.rs`. No upstream source files are vendored.
- License: MIT License, Copyright (c) Microsoft Corporation. Full text: https://github.com/microsoft/FreeHand/blob/main/LICENSE

---

## future-agi/omega — Apache License 2.0 (design reference)

- **Source**: https://github.com/future-agi/omega
- **Reference files**: `packages/memory/src/guards/poison-heuristics.ts`, `packages/memory/src/guards/poison-multilingual.ts`
- **Affected files**: `hubbot_manual.ts`, `broker.remote-hub.ts`, `services/hubbot-rust/crates/hubbot-rig/src/engine.rs`, `services/hubbot-rust/crates/hubbot-rig/src/decision.rs`, `services/hubbot-rust/crates/hubbot-rig/src/engine_inline_tests.rs`, `tests/test_shared_states_and_guide.py` — design-informed flag-only poison heuristics and trust tiers written for this project; no upstream source file is copied verbatim.
- **License**: Apache License 2.0

```text
Design reference: future-agi/omega, licensed under the Apache License,
Version 2.0 (the "License"). You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
License for the specific language governing permissions and limitations
under the License.
```

---

## NousResearch/hermes-agent (MIT License, design reference)

- **Source**: https://github.com/NousResearch/hermes-agent
- **Reference files**: `agent/background_review.py`, `agent/review_signals.py`, `approval/write_approval.py`, `cron/suggestions.py`, `tools/skill_manager_guards.py`
- **Affected files**: `services/hubbot-rust/crates/hubbot-rig/src/ask_rules.rs` (`LOOK_BACK_PROMPT`, `TURNS_PER_LOOK`) and `engine_offers.rs`: looking back at a conversation every few turns for a reusable skill, what is worth keeping and what is not, changing a skill before adding one, and never repeating a declined proposal. Written for this project in Korean; no upstream source file is copied verbatim.
- **License**: MIT License

```text
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

---

Third-Party Credentials and Fork Notice

Open-source forks and redistributions of Hermes Agent need their own Google
Cloud OAuth client and must not reuse Nous Research's Google Cloud OAuth Client
ID. A fork's or redistribution's own OAuth client will not get Connect with
Gemini access unless it is approved by Google. The MIT License above applies to
the software source code and does not grant permission to reuse Nous Research's
registered client credentials.
```

---

## tinyasr — GNU GPL v3.0 or later

- **Source**: https://github.com/dkaraush/tinyasr, https://crates.io/crates/tinyasr/0.1.0
- **Affected files**: `services/tinyasr-stt/` only. `peers-tinyasr` links the unmodified crate and is itself GPL-3.0-or-later. The hub starts it as a separate process and links none of it.
- **License**: GNU General Public License v3.0 or later. Full text: [`services/tinyasr-stt/LICENSE`](./services/tinyasr-stt/LICENSE)
- **Model files**: GPL-3.0-or-later. They are not in this repository: the hub downloads them from the upstream commit above. Trained mainly on YODAS v3 (https://huggingface.co/datasets/espnet/yodas3, ESPnet, CC BY 3.0, https://creativecommons.org/licenses/by/3.0/).
- **Voice activity detection**: Silero VAD (https://github.com/snakers4/silero-vad), MIT License, Copyright (c) 2020-present Silero Team. Downloaded with the models, not in this repository.
