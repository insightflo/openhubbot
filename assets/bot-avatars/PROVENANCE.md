# Bot Avatar v2 Character Set — Provenance & Lineage Record

> **Notice**: This document records exact asset provenance and lineage. **`PROVENANCE.md` does NOT itself constitute formal legal counsel or legal rights clearance.**

## Replacement of Prior Externally-Derived Assets (Complete Removal)
All 7 prior externally-derived v2 3D clay/mascot PNGs (formerly extracted from internal concept sheet `#21416`) have been **completely removed and replaced** in both Web (`assets/bot-avatars/{v2,v2-full}/`) and Mobile (`apps/mobile/assets/bot-avatars/{v2,v2-full}/`).

## 100% Original OpenHubBot Native Jelly/Slime v7 Lineage
All 14 bundled character PNGs under:
- `assets/bot-avatars/v2/*.png` (256×256 transparent RGBA, balanced 1:1 avatar framing for 24–44px UI)
- `assets/bot-avatars/v2-full/*.png` (256×256 transparent RGBA, full showcase framing for ≥64px profile/picker views)
- Exact byte-for-byte mirror copies under `apps/mobile/assets/bot-avatars/v2/` and `apps/mobile/assets/bot-avatars/v2-full/`

are **100% original OpenHubBot native jelly/slime characters** derived **solely** from:
1. OpenHubBot's own first-party legacy jelly/slime assets (`assets/bot-avatars/{herdr,hermes,muse,openbot,pickle}.png`), and
2. The CEO-approved native v7 master sheet:
   - File: `OpenHubBot-slime-v7-approved-20270102.png`
   - Dimensions: `1774×887` (4×2 grid, slot 8 empty)
   - Size: `1,246,784 bytes`
   - SHA-256: `6d68e99eddca30351889476b79776e777f325f035b7af26bac6e9b9a3c90ea0d`

- **ZERO external brand, mascot, or app-icon reference assets**: None of the 7 characters use or reference any external brand, third-party mascot, humanoid character, vendor logo, `CFBundleIconFile` package, or third-party app icon.
- **NO official endorsement or affiliation**: Agent labels identify internal OpenHubBot peer roles only and do not imply sponsorship, affiliation, or endorsement by any external tool or model vendor.

### Character Set Inventory (Web ↔ Mobile 100% SHA-256 Parity)
1. `herdr`: original golden rounded-square jelly + zigzag eyes + smile
   - `v2/herdr.png` SHA-256: `b2dd78ccff4ae22ee113f56f04849d90b5885bf31517513c548083d3224abebd`
   - `v2-full/herdr.png` SHA-256: `03c660681a21ca6fa4a863d024810ecadd150a1ce1de5381e65dc752e7d5337c`
2. `grokbot`: original slate-blue asymmetric jelly drop + subtle friendly soft slanted eyes
   - `v2/grokbot.png` SHA-256: `4b15061bfb630a5b704a9501db0454d66f981ffa581f8732c7d21fe38b4eddcc`
   - `v2-full/grokbot.png` SHA-256: `0542e85ef7fd7bfdb6d83efbd146db78d9706ef978cb932d9b7c3b3b1276767c`
3. `hermes`: original sky-blue pointed teardrop jelly + horizontal oval eyes
   - `v2/hermes.png` SHA-256: `ff09e2cc339dcfdfc6f06052adef136a4514a93a062e6174cc51c74995813bbe`
   - `v2-full/hermes.png` SHA-256: `8a3a99c0717237353aa94944b156a9a6d5bcd4f13de20f8476f1482883e24e95`
4. `muse`: original pink wavy cloud-jelly + crescent happy eyes + smile
   - `v2/muse.png` SHA-256: `5a3cc6cebca19014130e8391f83954b7040d0b67eacea2cb2977869c004f5c72`
   - `v2-full/muse.png` SHA-256: `0672bbf58d534cd193cd3bf8384c8f6ae0e0b44f4e7c305116babeba93da2070`
5. `claude`: original coral asymmetric mochi/bean jelly + vertical oval eyes + smile
   - `v2/claude.png` SHA-256: `ad78eb0ed2a97e7ca086df562c014101d72e12096081694ec442fa1f10cb7377`
   - `v2-full/claude.png` SHA-256: `e8709996649b0604ea1e16f90915f9f58e3b2e6a9986cf949100e4e190c8c730`
6. `openbot`: original purple fluffy fur-jelly + irregular zigzag eyes (color-decontaminated soft fur alpha)
   - `v2/openbot.png` SHA-256: `8b2c3d1a45662f47c6bd6521a138a556f51e2cda8b1724f7070ee81f63162b7b`
   - `v2-full/openbot.png` SHA-256: `d311721eb8cd433904c018515375987069171a3297fb391ebe97226d8a9da9f8`
7. `pickle` (opt-in `v2-pickle` only; never auto-switched for personal `role=pickle`/`bui` peers): original mint soft cloud + one-eye wink + smile
   - `v2/pickle.png` SHA-256: `3947603daadb1ec5670a0deb450dfa8dffc29905ab57c763a27b990c82a283ff`
   - `v2-full/pickle.png` SHA-256: `16f0c002954194f11954d0b62434db0caad56c8444b2ddae76af657f9ddc3cbd`

## HubBot Concept A & Legacy Slime Preservation
- Existing HubBot Concept A artwork (`assets/bot-avatars/hubbot-a.png` and `apps/mobile/assets/images/hubbot_avatar_a.png`), `assets/bot-avatars/full/hubbot-v2.png`, and all 14 legacy `assets/bot-avatars/*.png` assets are **100% preserved untouched**.

## Instant Toggle / Fallback
- All v2 character IDs and auto-default allowlists are centralized in Web (`web/dashboard/js/05c-bot-avatar-characters.js` -> `BOT_AVATAR_V2_CHARACTER_IDS`, `BOT_AVATAR_V2_AUTO_CHARACTER_IDS`), Mobile (`apps/mobile/lib/widgets/bot_avatar_character_assets.dart` -> `kBotAvatarV2CharacterIds`, `kBotAvatarV2AutoCharacterIds`), and Broker (`broker.remote-hub.ts` -> `BOT_AVATAR_V2_CHARACTERS`).
- Removing any character ID from those allowlists immediately and cleanly falls back to the built-in procedural vector slime renderer (`SlimeAvatarPainter` / `createBotSlimeSvg`) with zero broken images or database migrations.
