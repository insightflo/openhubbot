# Bot Avatar v2 Character Set — Provenance & Rights Notice

## Asset Origin
All files under:
- `assets/bot-avatars/v2/*.png` (256×256 transparent RGBA, face-centered crops)
- `assets/bot-avatars/v2-full/*.png` (256×256 transparent RGBA, full-character portraits)
- `assets/bot-avatars/full/hubbot-v2.png` (256×256 transparent RGBA, optional enlarged HubBot v2 clay portrait)
- Mirror copies under `apps/mobile/assets/bot-avatars/v2/` and `apps/mobile/assets/bot-avatars/v2-full/`

are **newly generated, original stylized 3D clay character reinterpretations** extracted from an internal concept sheet (`#21416`).

- **NOT redistributed third-party binaries or app icons**: None of these files are copied, extracted, or redistributed from third-party `CFBundleIconFile` packages, vendor icon bundles, or proprietary SDK assets.
- **NO official endorsement or affiliation**: Character motifs visually nod to agent archetypes used inside peers-bridge (`herdr`, `grokbot`, `hermes`, `muse`, `claude`, `openbot`, `pickle`) for in-app visual identification only and do not imply sponsorship, affiliation, or endorsement by any external tool or model vendor.

## HubBot Concept A Preservation
- Existing HubBot Concept A artwork (`assets/bot-avatars/hubbot-a.png` and `apps/mobile/assets/images/hubbot_avatar_a.png`) is **preserved untouched** as the default HubBot portrait.
- `assets/bot-avatars/full/hubbot-v2.png` is stored solely as an optional reference/enlarged asset and does not overwrite Concept A.

## Pre-Commercial Legal & Rights Review Notice
Before any commercial distribution, paid marketing, or app-store promotional use:
1. Conduct a formal intellectual-property, trade-dress, and personality/likeness review for all character motifs inspired by external tools or personas.
2. **Flagged for priority review**:
   - `hermes` (`v2/hermes.png`, `v2-full/hermes.png`): Stylized humanoid chibi motif — verify non-infringement and clearance against any third-party humanoid character or mascot likeness prior to commercial release.
   - `grokbot`, `claude`, `muse`, `openbot`: Verify stylized clay motifs remain clearly distinct from third-party trademarks/logos in commercial contexts.
3. **Easy Toggle / Replacement**:
   - All v2 character IDs are centralized in a single allowlist in Web (`web/dashboard/js/05c-bot-avatar-characters.js` -> `BOT_AVATAR_V2_CHARACTER_IDS`), Mobile (`apps/mobile/lib/widgets/bot_avatar_character_assets.dart` -> `kBotAvatarV2CharacterIds`), and Broker (`broker.remote-hub.ts` -> `BOT_AVATAR_V2_CHARACTERS`).
   - Removing any character ID from those allowlists immediately and cleanly falls back to the built-in procedural vector slime renderer (`SlimeAvatarPainter` / `createBotSlimeSvg`) with zero broken images or database migrations.
