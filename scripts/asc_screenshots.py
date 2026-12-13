#!/usr/bin/env python3
"""
Replace the iPhone screenshots of the version being prepared (MARKETING_VERSION in
project.yml) with fastlane/screenshots/<locale>/*.png, in file-name order. Copied from
beer-llama-ios/scripts/asc_screenshots.py for the 2.8 listing (2026-12-12).

Usage:
    python3 scripts/asc_screenshots.py --dry-run   # compare repo vs. ASC per locale, change nothing
    python3 scripts/asc_screenshots.py             # upload where they differ
    python3 scripts/asc_screenshots.py --help

Two slots, from one set of 1290×2796 (or 1320×2868) PNGs without alpha:
- APP_IPHONE_61, "iPhone with Dynamic Island (medium display)", 1206×2622 — the slot ASC's
  2026 layout requires (Beer Llama 1.0); the files are resized for it in memory.
- APP_IPHONE_67, the 6.7" set 2.7 shipped with. Replaced too, so large iPhones never keep
  the old raw screens; if ASC refuses uploads there, the stale set is deleted instead.
en-GB has no folder of its own: it gets the en-US screenshots (LOCALE_FOLDERS). Every file is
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
import hashlib, importlib.util, io, os, struct, sys, time, urllib.error, urllib.request

_spec = importlib.util.spec_from_file_location(
    "asc_new_version", os.path.join(os.path.dirname(os.path.abspath(__file__)), "asc_new_version.py"))
nv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nv)
asc = nv.asc

USAGE = "usage: asc_screenshots.py [--dry-run] [--help]"
SHOTS = os.environ.get("ASC_SCREENSHOTS_DIR", os.path.join(nv.ROOT, "fastlane", "screenshots"))
SIZES = {(1290, 2796), (1320, 2868)}          # what the repo holds
DISPLAY_TYPES = (("APP_IPHONE_61", (1206, 2622), True),    # (type, size, required)
                 ("APP_IPHONE_67", (1290, 2796), False))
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


def fitted(data, size):
    """PNG bytes at exactly `size`: scale to cover it, centre-crop the overflow (aspects differ < 1 %)."""
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    if im.size == size:
        return data
    w, h = size
    k = max(w / im.width, h / im.height)
    scaled = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
    left, top = (scaled.width - w) // 2, (scaled.height - h) // 2
    buf = io.BytesIO()
    scaled.crop((left, top, left + w, top + h)).save(buf, format="PNG")
    return buf.getvalue()


def for_slot(rows, size):
    """[(name, bytes, md5)] resized for one slot."""
    out = []
    for name, data, _ in rows:
        b = fitted(data, size)
        out.append((name, b, hashlib.md5(b).hexdigest()))
    return out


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


REFUSALS = {403, 409, 422}   # ASC saying no to the slot itself; anything else is transient: stop, re-run


def reserve(set_id, name, data):
    return asc.call("POST", "/v1/appScreenshots", {"data": {
        "type": "appScreenshots", "attributes": {"fileName": name, "fileSize": len(data)},
        "relationships": {"appScreenshotSet": {"data": {"type": "appScreenshotSets", "id": set_id}}}}})


def finish(shot, name, data, md5):
    """Upload a reserved screenshot's bytes and commit it with its MD5. -> its id."""
    for op in shot["attributes"].get("uploadOperations") or []:
        upload_part(op, data, name)
    s, r = asc.call("PATCH", f"/v1/appScreenshots/{shot['id']}", {"data": {
        "type": "appScreenshots", "id": shot["id"],
        "attributes": {"uploaded": True, "sourceFileChecksum": md5}}})
    if s != 200:
        asc.die(f"{name}: commit refused; the set is partial, re-run to repair", r)
    print(f"     uploaded {name}")
    return shot["id"]


def replace(set_id, rows, required=True):
    """-> the new screenshot ids, or None when an optional slot refuses uploads.

    On an optional slot the first upload is reserved BEFORE the old screenshots are
    deleted, so a refusal leaves the old set whole (the caller then deletes the set).
    """
    old = get(f"/v1/appScreenshotSets/{set_id}/appScreenshots", "the screenshot set")
    ids, todo = [], list(rows)
    if not required:
        name, data, md5 = todo.pop(0)
        s, r = reserve(set_id, name, data)
        if s in REFUSALS:
            print(f"     !! ASC refused uploads to this slot (HTTP {s}): {nv.asc_detail(r)}")
            return None
        if s != 201:
            asc.die(f"{name}: reservation failed (HTTP {s}); nothing deleted, re-run", r)
        ids.append(finish(r["data"], name, data, md5))
    for shot in old:
        s, r = asc.call("DELETE", f"/v1/appScreenshots/{shot['id']}")
        if s not in (200, 204):
            asc.die(f"could not delete screenshot {shot['id']}", r)
    for name, data, md5 in todo:
        s, r = reserve(set_id, name, data)
        if s != 201:
            asc.die(f"{name}: reservation refused; the set is partial, re-run to repair", r)
        ids.append(finish(r["data"], name, data, md5))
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


def sync_slot(locale, loc_id, shot_sets, display_type, rows, required, dry):
    label = f"{locale} {display_type}"
    current = next((x for x in shot_sets if x["attributes"]["screenshotDisplayType"] == display_type), None)
    if current is None and not required:
        print(f"  {label}: no set, nothing stale to replace")
        return
    have, states = [], []
    if current:
        shots, states = shot_states(current["id"])
        have = [x["attributes"].get("sourceFileChecksum") for x in shots]
    if have == [md5 for _, _, md5 in rows] and "FAILED" not in states:
        if all(s == "COMPLETE" for s in states):
            print(f"  {label}: {len(rows)} screenshots already current")
        else:
            print(f"  {label}: matches the repo, {'still processing' if dry else 'waiting for processing'}")
            if not dry:
                wait_processed(current["id"], len(rows))
        return
    print(f"  {label}: {'would replace' if dry else 'replacing'} {len(have)} with {len(rows)} "
          f"({', '.join(n for n, _, _ in rows)})")
    if dry:
        return
    if current is None:
        s, r = asc.call("POST", "/v1/appScreenshotSets", {"data": {
            "type": "appScreenshotSets", "attributes": {"screenshotDisplayType": display_type},
            "relationships": {"appStoreVersionLocalization": {
                "data": {"type": "appStoreVersionLocalizations", "id": loc_id}}}}})
        if s != 201:
            asc.die(f"{label}: could not create the screenshot set", r)
        current = r["data"]
    ids = replace(current["id"], rows, required)
    if ids is None:
        s, r = asc.call("DELETE", f"/v1/appScreenshotSets/{current['id']}")
        if s not in (200, 204):
            asc.die(f"{label}: could not delete the stale set (its old screenshots are intact);"
                    " remove it in the ASC web UI", r)
        print("   stale set deleted; large iPhones show the medium-display set")
        return
    wait_processed(current["id"], len(ids))
    s, r = asc.call("PATCH", f"/v1/appScreenshotSets/{current['id']}/relationships/appScreenshots",
                    {"data": [{"type": "appScreenshots", "id": i} for i in ids]})
    if s not in (200, 204):
        asc.die(f"{label}: could not order the screenshots", r)
    print("   ok, in file order")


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
        for display_type, size, required in DISPLAY_TYPES:
            sync_slot(locale, locs[locale], shot_sets, display_type, for_slot(rows, size), required, dry)
    if dry:
        print("\n(dry run — no changes made)")


if __name__ == "__main__":
    main()
