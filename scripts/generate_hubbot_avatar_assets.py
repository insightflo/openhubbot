#!/usr/bin/env python3
"""Regenerate the HubBot Concept A enlarged-crop avatar + app icon set.

Source of truth is the master Concept A artwork (1024x1024, dark-navy
background, character + crown centred). Two deterministic crops are derived:

* tight crop  (196, 132, 896, 832) — 700x700, character fills ~94% of the
  inscribed circle with zero crown clipping. Used for every surface that is
  masked to a circle/squircle with no safe-zone margin (web/mobile avatar,
  PWA icons, launcher mipmaps, all iOS AppIcon PNGs).
* loose crop  (140, 82, 940, 882) — 800x800, ~82% fill. Used only where a
  platform maskable safe zone must never clip the crown (PWA maskable icon,
  Android adaptive launcher foreground art).

All outputs are opaque RGB PNGs (iOS rejects alpha). The Android adaptive
foreground XML and every other launcher resource is intentionally untouched.

Usage:  python3 scripts/generate_hubbot_avatar_assets.py [master.jpg]
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
MASTER_DEFAULT = Path(
    "/Users/kwak/.gemini/antigravity-cli/brain/"
    "9997fd87-7e6a-4a65-86eb-c5002a5e0645/hubbot_icon_a_master_1797519881794.jpg"
)

TIGHT_BOX = (196, 132, 896, 832)  # 700x700
LOOSE_BOX = (140, 82, 940, 882)  # 800x800

ANDROID_RES = ROOT / "apps/mobile/android/app/src/main/res"
IOS_APPICON = ROOT / "apps/mobile/ios/Runner/Assets.xcassets/AppIcon.appiconset"

MIPMAP_SIZES = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}


def tight_outputs() -> list[tuple[Path, int]]:
    out = [
        (ROOT / "assets/bot-avatars/hubbot-a.png", 256),
        (ROOT / "apps/mobile/assets/images/hubbot_avatar_a.png", 256),
        (ROOT / "assets/pwa/icon-192.png", 192),
        (ROOT / "assets/pwa/icon-512.png", 512),
        (ROOT / "assets/pwa/apple-touch-icon.png", 180),
    ]
    for bucket, size in MIPMAP_SIZES.items():
        out.append((ANDROID_RES / bucket / "ic_launcher.png", size))
    # Preserve every existing iOS AppIcon PNG's exact pixel dimensions
    # (including the odd 167x167 for 83.5x83.5@2x).
    for png in sorted(IOS_APPICON.glob("*.png")):
        out.append((png, Image.open(png).size[0]))
    return out


def loose_outputs() -> list[tuple[Path, int]]:
    return [
        (ROOT / "assets/pwa/icon-maskable-512.png", 512),
        (ANDROID_RES / "drawable-nodpi/ic_launcher_foreground_art.png", 432),
    ]


def save_png(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(path, format="PNG", optimize=True)


def main() -> int:
    master_path = Path(sys.argv[1]) if len(sys.argv) > 1 else MASTER_DEFAULT
    if not master_path.is_file():
        print(f"master artwork not found: {master_path}", file=sys.stderr)
        return 1
    master = Image.open(master_path).convert("RGB")
    if master.size != (1024, 1024):
        print(f"unexpected master size: {master.size}", file=sys.stderr)
        return 1

    tight = master.crop(TIGHT_BOX)
    loose = master.crop(LOOSE_BOX)

    for source, outputs in ((tight, tight_outputs()), (loose, loose_outputs())):
        for path, size in outputs:
            save_png(source.resize((size, size), Image.Resampling.LANCZOS), path)
            print(f"wrote {path.relative_to(ROOT)} ({size}x{size})")

    # docs icon must be a byte-identical copy of the PWA 192 icon.
    docs_icon = ROOT / "docs/assets/icon-192.png"
    docs_icon.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "assets/pwa/icon-192.png", docs_icon)
    print(f"wrote {docs_icon.relative_to(ROOT)} (byte-identical copy)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
