#!/usr/bin/env python3
"""Captioned App Store screenshots for Lístkomat: a headline band over the real app capture.

    python3 scripts/caption_screenshots.py            # fastlane/screenshots/masters → fastlane/screenshots/<locale>/
    python3 scripts/caption_screenshots.py <masters> <out>

Masters are raw 1320×2868 captures from an iPhone Pro Max simulator (iOS 27.1), status bar at the real
time so it matches the countdown's "Platí do"; the Lock Screen in dark appearance. Output: 1290×2796 PNGs
in store order; scripts/asc_screenshots.py uploads them to the 6.7" slot and, resized, to the
required medium-display slot (1206×2622).
Layout copied from beer-llama-ios/scripts/caption_screenshots.py. Needs Pillow.

Order is the design (docs/listkomat/2026-12-12-app-store-listing-design.md in the apps hub): the first
three answer a searcher's questions — is this my ticket, what's the catch, does it work in my city.
Captions never mention price or "free"/"zdarma" (Guideline 2.3.7).

Capture recipe (2026-12-12, iPhone 17 Pro Max simulator, iOS 27.1; capture with `xcrun simctl io <udid>
screenshot --type=png`, the MCP screenshot is downscaled):
- Language: the app via `-AppleLanguages (cs)` / `(en)`; the Lock Screen date follows the SYSTEM language,
  so for cs: `simctl spawn <udid> defaults write -g AppleLanguages -array cs en` + reboot.
- Location Prague (`simctl location <udid> set 50.0870,14.4208`); dismiss the foreign-SIM notice once.
- Status bar: `simctl status_bar <udid> override --time "$(date +%H:%M)" …` so it matches "Platí do"; never
  9:41 (a running ticket shows the real time). A `--time` override also fakes the Lock Screen DATE (1. 1.):
  for the Lock Screen override everything but the time.
- Tapping a ticket in the simulator starts the countdown + Live Activity (no SMS composer there);
  "Potvrdit nyní" skips Prague's 2-minute wait.
- Lock Screen: hardware lock buttons and edge swipes don't reach iOS 27.1 via AXe; Jiri presses ⌘L in the
  Simulator window. Unlock once after any reboot first (before the first unlock iOS hides the timer as
  "28:––"). After locking, the screen sits dimmed (always-on: no status bar, "28:––"); it wakes on
  `simctl status_bar <udid> clear` + override, or the Simulator window's 3×3-squares button (same moment,
  either works). First lock also asks "Allow Live Activities" — tap Allow. Dark appearance reads best.
- Live map: capture when Prague runs the day network (night lines 91–99/9xx look odd), ~05:30–23:00 CET.
- Rain (shot 6): four quick taps on the 🦄 button, capture ~0.5 s later.
"""
import os
import sys

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1290, 2796
BG = (86, 196, 207)          # brand teal #56C4CF (Shared/BrandColor.swift)
INK = (28, 28, 30)           # #1C1C1E
SHADOW = (24, 92, 99)        # teal, darkened: the card's drop shadow
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT = os.path.join(ROOT, "Listkomat", "Resources", "Fonts", "AlteHaasGroteskBold.ttf")

# Lifted, enlarged copy of one master region (x0, y0, x1, y1 in master pixels, zoom), so the thing that
# makes a shot different reads at search-result size: the countdown banner, the Lock Screen card.
BANNER = (0, 508, 1320, 712, 1.22)
LIVE_ACTIVITY = (36, 2226, 1284, 2448, 1.22)

# master file → (cs headline, en headline[, callout]); "\n" splits the two lines.
CAPTIONS = [
    ("01-praha-list.png", "Jízdenka na MHD\njednou SMSkou", "Transit ticket\nin one text"),
    ("02-praha-countdown.png", "Bez registrace,\nkreditu i internetu", "No account, no top-up,\nno data", BANNER),
    ("03-cities.png", "10 měst\nv jedné appce", "10 Czech cities,\none app"),
    ("04-lockscreen.png", "Platnost lístku\nna zamčené obrazovce", "Ticket countdown\non your Lock Screen", LIVE_ACTIVITY),
    ("05-map.png", "Živá mapa MHD\nv Praze a Brně", "Live transit map\nin Prague and Brno"),
    ("06-theme.png", "Vyberte si\nvzhled", "Pick your\nlook"),
]
LOCALES = (("cs", 1), ("en-US", 2))


def headline(draw, text, top):
    size = 104
    while True:  # shrink until the widest line fits with margins
        f = ImageFont.truetype(FONT, size)
        widths = [draw.textlength(line, font=f) for line in text.split("\n")]
        if max(widths) <= W - 140 or size <= 64:
            break
        size -= 2
    y = top
    for line, w in zip(text.split("\n"), widths):
        draw.text(((W - w) / 2, y), line, font=f, fill=INK)
        y += int(size * 1.16)
    return y


def lift(canvas, master, region, scale, origin):
    """Paste `region` of `master` back over its own spot, `zoom`× larger, rounded, with a shadow."""
    x0, y0, x1, y1, zoom = region
    cw, ch = round((x1 - x0) * scale * zoom), round((y1 - y0) * scale * zoom)
    card = master.crop((x0, y0, x1, y1)).resize((cw, ch), Image.LANCZOS)
    cx = origin[0] + (x0 + x1) / 2 * scale
    cy = origin[1] + (y0 + y1) / 2 * scale
    px, py = round(cx - cw / 2), round(cy - ch / 2)
    radius = 40
    mask = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw - 1, ch - 1), radius, fill=255)
    shadow = Image.new("L", (cw + 100, ch + 100), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((50, 50, cw + 49, ch + 49), radius, fill=150)
    shadow = shadow.filter(ImageFilter.GaussianBlur(24))
    canvas.paste((0, 0, 0), (px - 50, py - 34), shadow)
    canvas.paste(card, (px, py), mask)


def compose(shot_path, text, callout=None):
    canvas = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(canvas)
    bottom = headline(draw, text, 160)

    master = Image.open(shot_path).convert("RGB")
    shot = master
    sw = 1060
    sh = round(shot.height * sw / shot.width)
    shot = shot.resize((sw, sh), Image.LANCZOS)
    radius = 72
    mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, sw - 1, sh - 1), radius, fill=255)

    # The capture bleeds off the bottom edge on purpose (as in Beer Llama).
    x, y = (W - sw) // 2, max(bottom + 70, 540)
    shadow = Image.new("L", (sw + 120, sh + 120), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((60, 60, sw + 59, sh + 59), radius, fill=120)
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    canvas.paste(SHADOW, (x - 60, y - 40), shadow)
    canvas.paste(shot, (x, y), mask)
    if callout:
        lift(canvas, master, callout, sw / master.width, (x, y))
    return canvas


def main():
    shots = os.path.join(ROOT, "fastlane", "screenshots")
    masters, out = (sys.argv[1], sys.argv[2]) if len(sys.argv) == 3 else (os.path.join(shots, "masters"), shots)
    missing = 0
    for loc, idx in LOCALES:
        os.makedirs(os.path.join(out, loc), exist_ok=True)
        for row in CAPTIONS:
            src = os.path.join(masters, loc, row[0])
            if not os.path.exists(src):
                print(f"{loc} {row[0]}: MISSING master, skipped")
                missing += 1
                continue
            compose(src, row[idx], row[3] if len(row) > 3 else None).save(os.path.join(out, loc, row[0]), optimize=True)
            print(loc, row[0])
    sys.exit(1 if missing else 0)


if __name__ == "__main__":
    main()
