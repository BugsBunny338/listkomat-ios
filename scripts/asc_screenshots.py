#!/usr/bin/env python3
"""
Replace the iPhone screenshots of the version being prepared (MARKETING_VERSION in
project.yml) with fastlane/screenshots/<locale>/*.png, in file-name order. Copied from
beer-llama-ios/scripts/asc_screenshots.py for the 2.8 listing (2026-12-12).

Usage:
    python3 scripts/asc_screenshots.py --dry-run   # compare repo vs. ASC per locale, change nothing
    python3 scripts/asc_screenshots.py             # upload where they differ
    python3 scripts/asc_screenshots.py --help

The slot is ASC's 6.7"/6.9" iPhone set (display type APP_IPHONE_67, the one 2.7
used): 1290×2796 or 1320×2868 portrait, PNG without alpha. en-GB has no folder of its
own: it gets the en-US screenshots (LOCALE_FOLDERS). Every file is
checked, every locale folder must hold the same file names, and every locale must exist on the
version, before any write. A locale
whose screenshots already match the repo (same MD5s in the same order, all
processed) is left alone, so a re-run is a no-op; a matching set that is still
processing is waited on. Otherwise its set is emptied and the files are
reserved, uploaded, committed with their MD5, waited on until Apple has
processed them (UPLOAD_COMPLETE → COMPLETE, often ~10 min) and put in file order.

The old set is deleted before the new one is uploaded (a set holds at most 10).
If an upload fails part-way the script stops with a message and the set is
partial: re-run to repair (the checksums no longer match, so it replaces again).

Only a version in asc_new_version.SAFE_TO_EDIT is touched (screenshots of a live
or in-review version can't change). Run asc_new_version.py first: it creates the
version and its locales. Any other argument is refused before anything reaches
App Store Connect.
"""
import hashlib, importlib.util, os, struct, sys, time, urllib.error, urllib.request

_spec = importlib.util.spec_from_file_location(
    "asc_new_version", os.path.join(os.path.dirname(os.path.abspath(__file__)), "asc_new_version.py"))
nv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nv)
asc = nv.asc

USAGE = "usage: asc_screenshots.py [--dry-run] [--help]"
SHOTS = os.environ.get("ASC_SCREENSHOTS_DIR", os.path.join(nv.ROOT, "fastlane", "screenshots"))
DISPLAY_TYPE = "APP_IPHONE_67"
SIZES = {(1290, 2796), (1320, 2868)}
LOCALE_FOLDERS = {"en-GB": "en-US"}   # ASC locale → screenshot folder it shares
ALPHA_COLOUR_TYPES = {4, 6}   # PNG greyscale+alpha, RGBA
WAIT_SECONDS = 1800
POLL_SECONDS = 20
UPLOAD_TIMEOUT = 120


def png_info(path):
    """(width, height, colour type) from the PNG's IHDR chunk."""
    with open(path, "rb") as f:
        head = f.read(26)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        asc.die(f"{path}: not a PNG")
    width, height = struct.unpack(">II", head[16:24])
    return width, height, head[25]


def repo_sets():
    """{locale: [(name, bytes, md5)]} from the locale folders (masters/ and dot-folders ignored)."""
    sets = {}
    for locale in sorted(os.listdir(SHOTS)):
        folder = os.path.join(SHOTS, locale)
        if locale == "masters" or locale.startswith(".") or not os.path.isdir(folder):
            continue
        files = sorted(f for f in os.listdir(folder) if f.lower().endswith(".png"))
        if not files:
            continue
        rows = []
        for name in files:
            path = os.path.join(folder, name)
            width, height, colour = png_info(path)
            if (width, height) not in SIZES:
                asc.die(f"{path}: {width}×{height}, the slot takes 1290×2796 or 1320×2868")
            if colour in ALPHA_COLOUR_TYPES:
                asc.die(f"{path}: has an alpha channel; flatten it (ASC refuses transparent screenshots)")
            with open(path, "rb") as f:
                data = f.read()
            rows.append((name, data, hashlib.md5(data).hexdigest()))
        if len(rows) > 10:
            asc.die(f"{folder}: {len(rows)} screenshots, ASC takes at most 10")
        sets[locale] = rows
    if not sets:
        asc.die(f"no screenshots under {SHOTS}")
    names = {locale: [n for n, _, _ in rows] for locale, rows in sets.items()}
    first = next(iter(names))
    for locale, files in names.items():
        if files != names[first]:
            asc.die(f"{locale} has {', '.join(files)} but {first} has {', '.join(names[first])}: "
                    "every locale carries the same shots, in the same order")
    for locale, folder in LOCALE_FOLDERS.items():
        if folder in sets and locale not in sets:
            sets[locale] = sets[folder]
    return sets


def target_version():
    wanted = nv.marketing_version()
    v = nv.find_version(wanted)
    if v is None:
        asc.die(f"version {wanted} doesn't exist yet: run scripts/asc_new_version.py first")
    state = asc.version_state(v["attributes"])
    if state not in nv.SAFE_TO_EDIT:
        asc.die(f"version {wanted} is {state}: its screenshots can't change")
    return v


def get(path, what):
    s, r = asc.call("GET", path)
    if s != 200:
        asc.die(f"could not read {what}", r)
    return r.get("data", [])


def upload_part(op, data, name):
    """One of the upload operations ASC returns: a raw PUT of a byte range to Apple's upload host."""
    chunk = data[op["offset"]:op["offset"] + op["length"]]
    req = urllib.request.Request(op["url"], data=chunk, method=op.get("method", "PUT"))
    for h in op.get("requestHeaders") or []:
        req.add_header(h["name"], h["value"])
    try:
        with urllib.request.urlopen(req, timeout=UPLOAD_TIMEOUT):
            pass
    except (urllib.error.URLError, OSError) as e:   # HTTPError is a URLError; a timeout is an OSError
        asc.die(f"{name}: upload failed ({e}); the set is partial, re-run to repair")


def shot_states(set_id):
    shots = get(f"/v1/appScreenshotSets/{set_id}/appScreenshots", "the screenshot set")
    return shots, [((x["attributes"].get("assetDeliveryState") or {}).get("state")) for x in shots]


def replace(set_id, rows):
    for old in get(f"/v1/appScreenshotSets/{set_id}/appScreenshots", "the screenshot set"):
        s, r = asc.call("DELETE", f"/v1/appScreenshots/{old['id']}")
        if s not in (200, 204):
            asc.die(f"could not delete screenshot {old['id']}", r)
    ids = []
    for name, data, md5 in rows:
        s, r = asc.call("POST", "/v1/appScreenshots", {"data": {
            "type": "appScreenshots", "attributes": {"fileName": name, "fileSize": len(data)},
            "relationships": {"appScreenshotSet": {"data": {"type": "appScreenshotSets", "id": set_id}}}}})
        if s != 201:
            asc.die(f"{name}: reservation refused; the set is partial, re-run to repair", r)
        shot = r["data"]
        for op in shot["attributes"].get("uploadOperations") or []:
            upload_part(op, data, name)
        s, r = asc.call("PATCH", f"/v1/appScreenshots/{shot['id']}", {"data": {
            "type": "appScreenshots", "id": shot["id"],
            "attributes": {"uploaded": True, "sourceFileChecksum": md5}}})
        if s != 200:
            asc.die(f"{name}: commit refused; the set is partial, re-run to repair", r)
        print(f"     uploaded {name}")
        ids.append(shot["id"])
    return ids


def wait_processed(set_id, count):
    deadline = time.time() + WAIT_SECONDS
    while True:
        shots, states = shot_states(set_id)
        if "FAILED" in states:
            asc.die("Apple failed to process a screenshot; re-run to replace the set", shots)
        if len(states) == count and all(s == "COMPLETE" for s in states):
            return
        if time.time() > deadline:
            asc.die(f"screenshots still processing after {WAIT_SECONDS // 60} min: {states}; re-run later")
        print(f"     processing… {states.count('COMPLETE')}/{count} done")
        time.sleep(POLL_SECONDS)


def main():
    args = sys.argv[1:]
    if "-h" in args or "--help" in args:
        print(__doc__)
        return
    unknown = [a for a in args if a != "--dry-run"]
    if unknown:
        print(f"unknown argument(s): {' '.join(unknown)}\n{USAGE}", file=sys.stderr)
        sys.exit(2)
    dry = "--dry-run" in args

    sets = repo_sets()
    version = target_version()
    print(f"version {version['attributes']['versionString']} ({asc.version_state(version['attributes'])})")
    locs = {l["attributes"]["locale"]: l["id"] for l in
            get(f"/v1/appStoreVersions/{version['id']}/appStoreVersionLocalizations", "the version's locales")}
    missing = [l for l in sets if l not in locs]
    if missing:
        asc.die(f"version has no locale {', '.join(missing)} (run asc_new_version.py)")
    for locale in sorted(set(locs) - set(sets)):
        print(f"  {locale}: no folder in fastlane/screenshots, left as it is")

    for locale, rows in sets.items():
        shot_sets = get(f"/v1/appStoreVersionLocalizations/{locs[locale]}/appScreenshotSets", f"{locale} sets")
        current = next((x for x in shot_sets if x["attributes"]["screenshotDisplayType"] == DISPLAY_TYPE), None)
        have, states = [], []
        if current:
            shots, states = shot_states(current["id"])
            have = [x["attributes"].get("sourceFileChecksum") for x in shots]
        if have == [md5 for _, _, md5 in rows] and "FAILED" not in states:
            if all(s == "COMPLETE" for s in states):
                print(f"  {locale}: {len(rows)} screenshots already current")
            else:
                print(f"  {locale}: matches the repo, {'still processing' if dry else 'waiting for processing'}")
                if not dry:
                    wait_processed(current["id"], len(rows))
            continue
        print(f"  {locale}: {'would replace' if dry else 'replacing'} {len(have)} with {len(rows)} "
              f"({', '.join(n for n, _, _ in rows)})")
        if dry:
            continue
        if current is None:
            s, r = asc.call("POST", "/v1/appScreenshotSets", {"data": {
                "type": "appScreenshotSets", "attributes": {"screenshotDisplayType": DISPLAY_TYPE},
                "relationships": {"appStoreVersionLocalization": {
                    "data": {"type": "appStoreVersionLocalizations", "id": locs[locale]}}}}})
            if s != 201:
                asc.die(f"{locale}: could not create the screenshot set", r)
            current = r["data"]
        ids = replace(current["id"], rows)
        wait_processed(current["id"], len(ids))
        s, r = asc.call("PATCH", f"/v1/appScreenshotSets/{current['id']}/relationships/appScreenshots",
                        {"data": [{"type": "appScreenshots", "id": i} for i in ids]})
        if s not in (200, 204):
            asc.die(f"{locale}: could not order the screenshots", r)
        print("   ok, in file order")
    if dry:
        print("\n(dry run — no changes made)")


if __name__ == "__main__":
    main()
