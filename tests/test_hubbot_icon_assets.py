"""Tests for OpenHubBot Concept A icon asset replacement (Gate 1, Track 1).

Structural checks: existence, exact pixel dimensions, byte-identity, XML validity.
Content-integrity checks: deep-navy corners, bright teal-mint center, 16x16 MAD
cross-platform parity, SHA256 change vs legacy pre-replacement icon.
"""
import hashlib
import json
import os
import unittest
import xml.etree.ElementTree as ET

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ANDROID_RES = os.path.join(ROOT, "apps/mobile/android/app/src/main/res")
IOS_APPICON = os.path.join(ROOT, "apps/mobile/ios/Runner/Assets.xcassets/AppIcon.appiconset")
LEGACY_SHA256 = "99d6dcfc5383a2f429b899bf22175f30aada9e05ea1ddc739b56d30de5e5fedd"

MIPMAP_SIZES = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}


def load_rgb(path):
    return Image.open(path).convert("RGB")


def mad16(path):
    img = load_rgb(path).resize((16, 16), Image.Resampling.LANCZOS)
    return list(img.getdata())


class TestStructural(unittest.TestCase):

    def test_pwa_icons_exist_with_exact_dimensions(self):
        for name, size in [("icon-512.png", 512), ("icon-maskable-512.png", 512),
                           ("icon-192.png", 192), ("apple-touch-icon.png", 180)]:
            path = os.path.join(ROOT, "assets/pwa", name)
            with self.subTest(name=name):
                self.assertTrue(os.path.isfile(path), path)
                self.assertEqual(Image.open(path).size, (size, size))

    def test_docs_icon_is_byte_identical_copy(self):
        pwa = os.path.join(ROOT, "assets/pwa/icon-192.png")
        docs = os.path.join(ROOT, "docs/assets/icon-192.png")
        self.assertTrue(os.path.isfile(docs))
        with open(pwa, "rb") as f1, open(docs, "rb") as f2:
            self.assertEqual(f1.read(), f2.read())
        self.assertEqual(Image.open(docs).size, (192, 192))

    def test_android_mipmaps_exact_dimensions(self):
        for bucket, size in MIPMAP_SIZES.items():
            path = os.path.join(ANDROID_RES, bucket, "ic_launcher.png")
            with self.subTest(bucket=bucket):
                self.assertTrue(os.path.isfile(path), path)
                self.assertEqual(Image.open(path).size, (size, size))

    def test_android_adaptive_foreground_art(self):
        path = os.path.join(ANDROID_RES, "drawable-nodpi/ic_launcher_foreground_art.png")
        self.assertTrue(os.path.isfile(path), path)
        self.assertEqual(Image.open(path).size, (432, 432))

    def test_adaptive_icon_xml_valid_and_references_art(self):
        path = os.path.join(ANDROID_RES, "mipmap-anydpi-v26/ic_launcher.xml")
        self.assertTrue(os.path.isfile(path))
        tree = ET.parse(path)  # raises on invalid XML
        ns = {"android": "http://schemas.android.com/apk/res/android"}
        fg = tree.getroot().find("foreground", ns)
        self.assertIsNotNone(fg)
        self.assertEqual(fg.get("{http://schemas.android.com/apk/res/android}drawable"),
                         "@drawable/ic_launcher_foreground_art")
        bg = tree.getroot().find("background", ns)
        self.assertIsNotNone(bg)
        self.assertEqual(bg.get("{http://schemas.android.com/apk/res/android}drawable"),
                         "@color/ic_launcher_background")

    def test_legacy_notification_foreground_xml_intact(self):
        path = os.path.join(ANDROID_RES, "drawable/ic_launcher_foreground.xml")
        self.assertTrue(os.path.isfile(path), path)
        ET.parse(path)  # still valid XML

    def test_colors_xml_has_concept_a_background(self):
        path = os.path.join(ANDROID_RES, "values/colors.xml")
        tree = ET.parse(path)
        color = tree.getroot().find("color")
        self.assertEqual(color.get("name"), "ic_launcher_background")
        self.assertEqual(color.text.strip().upper(), "#0F172A")

    def test_manifest_has_no_dangling_round_icon(self):
        path = os.path.join(ROOT, "apps/mobile/android/app/src/main/AndroidManifest.xml")
        tree = ET.parse(path)
        ns = "{http://schemas.android.com/apk/res/android}"
        app = tree.getroot().find("application")
        self.assertIsNotNone(app)
        round_icon = app.get(ns + "roundIcon")
        if round_icon is not None:
            # if declared, the referenced resource must exist
            name = round_icon.split("/")[-1]
            hits = []
            for bucket in os.listdir(ANDROID_RES):
                if bucket.startswith("mipmap") or bucket.startswith("drawable"):
                    if os.path.isfile(os.path.join(ANDROID_RES, bucket, name + ".xml")) or \
                       os.path.isfile(os.path.join(ANDROID_RES, bucket, name + ".png")):
                        hits.append(bucket)
            self.assertTrue(hits, f"dangling roundIcon reference: {round_icon}")

    def test_ios_icons_match_contents_json_and_are_opaque_rgb(self):
        with open(os.path.join(IOS_APPICON, "Contents.json")) as f:
            contents = json.load(f)
        self.assertTrue(contents["images"])
        for entry in contents["images"]:
            fname = entry["filename"]
            w, h = (float(x) for x in entry["size"].split("x"))
            scale = int(entry["scale"].rstrip("x"))
            path = os.path.join(IOS_APPICON, fname)
            with self.subTest(icon=fname):
                self.assertTrue(os.path.isfile(path), path)
                img = Image.open(path)
                self.assertEqual(img.size, (round(w * scale), round(h * scale)))
                if fname == "Icon-App-83.5x83.5@2x.png":
                    self.assertEqual(img.size, (167, 167),
                                     "83.5x83.5@2x must be exactly 167x167")
                self.assertEqual(img.mode, "RGB", "iOS icons must be opaque RGB (no alpha)")


class TestContentIntegrity(unittest.TestCase):
    """Proves the icons are the new Concept A character, not the old geometric asterisk."""

    def _assert_concept_a(self, path, check_corners=True):
        img = load_rgb(path)
        w, h = img.size
        if check_corners:
            for (x, y) in [(2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3)]:
                r, g, b = img.getpixel((x, y))
                self.assertLess(r, 35, f"{path}: corner ({x},{y}) R={r}")
                self.assertLess(g, 45, f"{path}: corner ({x},{y}) G={g}")
                self.assertLess(b, 70, f"{path}: corner ({x},{y}) B={b}")
        # center region: at least one bright teal-mint pixel
        cx, cy = w // 2, h // 2
        found = False
        for dx in range(-w // 8, w // 8 + 1, max(1, w // 32)):
            for dy in range(-h // 8, h // 8 + 1, max(1, h // 32)):
                r, g, b = img.getpixel((cx + dx, cy + dy))
                if g > 140 and b > 140 and g > r + 20:
                    found = True
                    break
            if found:
                break
        self.assertTrue(found, f"{path}: no bright teal-mint pixel near center")

    def test_pwa_and_docs_icons_show_concept_a(self):
        for path in [os.path.join(ROOT, "assets/pwa/icon-512.png"),
                     os.path.join(ROOT, "assets/pwa/icon-maskable-512.png"),
                     os.path.join(ROOT, "assets/pwa/icon-192.png"),
                     os.path.join(ROOT, "assets/pwa/apple-touch-icon.png"),
                     os.path.join(ROOT, "docs/assets/icon-192.png")]:
            with self.subTest(path=path):
                self._assert_concept_a(path)

    def test_android_icons_show_concept_a(self):
        for bucket, _ in MIPMAP_SIZES.items():
            path = os.path.join(ANDROID_RES, bucket, "ic_launcher.png")
            with self.subTest(bucket=bucket):
                self._assert_concept_a(path)
        self._assert_concept_a(os.path.join(ANDROID_RES, "drawable-nodpi/ic_launcher_foreground_art.png"))

    def test_ios_icons_show_concept_a(self):
        with open(os.path.join(IOS_APPICON, "Contents.json")) as f:
            contents = json.load(f)
        for entry in contents["images"]:
            path = os.path.join(IOS_APPICON, entry["filename"])
            with self.subTest(icon=entry["filename"]):
                self._assert_concept_a(path)

    def test_cross_platform_16x16_parity(self):
        pwa = mad16(os.path.join(ROOT, "assets/pwa/icon-512.png"))
        android = mad16(os.path.join(ANDROID_RES, "mipmap-xxxhdpi/ic_launcher.png"))
        ios = mad16(os.path.join(IOS_APPICON, "Icon-App-1024x1024@1x.png"))
        for other, label in [(android, "android"), (ios, "ios")]:
            total = sum(abs(p[0] - o[0]) + abs(p[1] - o[1]) + abs(p[2] - o[2])
                        for p, o in zip(pwa, other))
            mad = total / (16 * 16 * 3)
            self.assertLess(mad, 12, f"PWA vs {label} MAD={mad:.2f} >= 12")

    def test_icon_512_sha256_differs_from_legacy(self):
        path = os.path.join(ROOT, "assets/pwa/icon-512.png")
        with open(path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        self.assertNotEqual(sha, LEGACY_SHA256)


if __name__ == "__main__":
    unittest.main()
