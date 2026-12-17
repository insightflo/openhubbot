#!/usr/bin/env python3
"""Regenerate OpenHubBot Concept A app icon assets from the production master.

Source: Concept A master JPEG (Teal Spark Jelly-Blob with mini crown).
Outputs: PWA icons, docs copy, Android mipmaps + adaptive foreground, iOS AppIcon set.
Resampling: Pillow Image.Resampling.LANCZOS.
"""
import json
import os
import shutil

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MASTER = "/Users/kwak/.gemini/antigravity-cli/brain/9997fd87-7e6a-4a65-86eb-c5002a5e0645/hubbot_icon_a_master_1797519881794.jpg"
BG = (15, 23, 42)  # #0F172A

ANDROID_RES = os.path.join(ROOT, "apps/mobile/android/app/src/main/res")
IOS_APPICON = os.path.join(ROOT, "apps/mobile/ios/Runner/Assets.xcassets/AppIcon.appiconset")

MIPMAPS = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}


def load_master():
    img = Image.open(MASTER).convert("RGB")
    return img


def make_plain(master, size):
    """Full-bleed icon (PWA, Android legacy mipmaps, iOS)."""
    return master.resize((size, size), Image.Resampling.LANCZOS)


def make_safe_zone(master, size, ratio):
    """Character scaled to `ratio` of canvas, centered on BG color."""
    canvas = Image.new("RGB", (size, size), BG)
    inner = int(round(size * ratio))
    # crop master to square content then scale
    char = master.resize((inner, inner), Image.Resampling.LANCZOS)
    off = (size - inner) // 2
    canvas.paste(char, (off, off))
    return canvas


def save(img, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path, "PNG", optimize=True)


def main():
    master = load_master()

    # --- PWA & docs ---
    save(make_plain(master, 512), os.path.join(ROOT, "assets/pwa/icon-512.png"))
    save(make_safe_zone(master, 512, 0.80), os.path.join(ROOT, "assets/pwa/icon-maskable-512.png"))
    pwa192 = os.path.join(ROOT, "assets/pwa/icon-192.png")
    save(make_plain(master, 192), pwa192)
    save(make_plain(master, 180), os.path.join(ROOT, "assets/pwa/apple-touch-icon.png"))
    shutil.copyfile(pwa192, os.path.join(ROOT, "docs/assets/icon-192.png"))

    # --- Android legacy mipmaps (full-bleed) ---
    for bucket, size in MIPMAPS.items():
        save(make_plain(master, size), os.path.join(ANDROID_RES, bucket, "ic_launcher.png"))

    # --- Android adaptive foreground art (432x432, 72% safe zone) ---
    save(make_safe_zone(master, 432, 0.72),
         os.path.join(ANDROID_RES, "drawable-nodpi/ic_launcher_foreground_art.png"))

    # --- iOS AppIcon set per Contents.json ---
    with open(os.path.join(IOS_APPICON, "Contents.json")) as f:
        contents = json.load(f)
    for entry in contents["images"]:
        fname = entry["filename"]
        size_str, scale = entry["size"], entry["scale"]
        w, h = (int(float(x)) for x in size_str.split("x"))
        px_w = int(w * float(scale[:-1]))
        px_h = int(h * float(scale[:-1]))
        assert px_w == px_h, f"non-square icon: {fname}"
        save(make_plain(master, px_w), os.path.join(IOS_APPICON, fname))

    print("done")


if __name__ == "__main__":
    main()
