# Bot Avatar v2 Character Set — Provenance & Lineage Notice

> **Important Legal Disclaimer — NOT Rights Clearance**:
> This document records design lineage and visual inspiration only. **`PROVENANCE.md` does NOT itself constitute legal rights clearance, trademark clearance, or copyright clearance.** Formal pre-public-release legal/rights review and explicit written sign-off are required before any public or commercial redistribution.

## Asset Origin & Lineage
All files under:
- `assets/bot-avatars/v2/*.png` (256×256 transparent RGBA, tight face-centered crops)
- `assets/bot-avatars/v2-full/*.png` (256×256 transparent RGBA, full-character portraits)
- `assets/bot-avatars/full/hubbot-v2.png` (256×256 transparent RGBA, optional enlarged HubBot v2 clay portrait)
- Mirror copies under `apps/mobile/assets/bot-avatars/v2/` and `apps/mobile/assets/bot-avatars/v2-full/`

are **newly generated 3D clay characters inspired by their respective official originals / app-icon motifs**, extracted from an internal concept sheet (`#21416`):

- `herdr`: newly generated 3D clay ram character inspired by the official Herdr app icon.
- `grokbot`: newly generated 3D clay mascot character inspired by the official Grok / xAI app icon motif.
- `hermes`: newly generated 3D clay chibi character inspired by the official Hermes agent mascot motif.
- `muse`: newly generated 3D clay character inspired by the official Muse app icon motif.
- `claude`: newly generated 3D clay character inspired by the official Claude / Anthropic motif.
- `openbot`: newly generated 3D clay character inspired by the official OpenBot app icon motif.
- `pickle` (opt-in `v2-pickle` only; never auto-switched for personal `role=pickle` peers): newly generated 3D clay cloud/dot character inspired by the official Pickle / Dot motif.
- `hubbot-v2` (optional reference asset only): newly generated 3D clay character inspired by HubBot Concept A.

- **NOT redistributed third-party binaries or app icons**: None of these files are copied, extracted, or redistributed from third-party `CFBundleIconFile` packages, vendor icon bundles, or proprietary SDK assets.
- **NO official endorsement or affiliation**: Visual inspiration is for in-app agent identification only and does not imply sponsorship, affiliation, or endorsement by any external tool, model vendor, or icon owner.

## HubBot Concept A Preservation
- Existing HubBot Concept A artwork (`assets/bot-avatars/hubbot-a.png` and `apps/mobile/assets/images/hubbot_avatar_a.png`) is **preserved untouched** as the default HubBot portrait.
- `assets/bot-avatars/full/hubbot-v2.png` is stored solely as an optional reference/enlarged asset and does not overwrite Concept A.

## Mandatory Pre-Public-Release & Pre-Commercial Rights Review
Because this file is a provenance/lineage record and **not legal clearance**, the following review and sign-off are required before public release, commercial distribution, paid marketing, or app-store promotional use:
1. Obtain formal intellectual-property, trademark, trade-dress, and character-likeness review and sign-off covering every newly generated character inspired by an official app icon or external mascot.
2. **Flagged for priority review**:
   - `hermes` (`v2/hermes.png`, `v2-full/hermes.png`): Newly generated stylized humanoid chibi character inspired by the Hermes mascot — verify non-infringement and clearance against any third-party humanoid character or mascot likeness prior to public/commercial release.
   - `grokbot`, `claude`, `muse`, `openbot`, `herdr`, `pickle`: Verify each newly generated stylized clay character remains clearly distinct from third-party trademarks/logos and cleared for public/commercial redistribution.
3. **Instant Toggle / Fallback**:
   - All v2 character IDs and auto-default allowlists are centralized in Web (`web/dashboard/js/05c-bot-avatar-characters.js` -> `BOT_AVATAR_V2_CHARACTER_IDS`, `BOT_AVATAR_V2_AUTO_CHARACTER_IDS`), Mobile (`apps/mobile/lib/widgets/bot_avatar_character_assets.dart` -> `kBotAvatarV2CharacterIds`, `kBotAvatarV2AutoCharacterIds`), and Broker (`broker.remote-hub.ts` -> `BOT_AVATAR_V2_CHARACTERS`).
   - Removing any character ID from those allowlists immediately and cleanly falls back to the built-in procedural vector slime renderer (`SlimeAvatarPainter` / `createBotSlimeSvg`) with zero broken images or database migrations.
