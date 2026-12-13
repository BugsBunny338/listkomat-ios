# Lístkomat — agent context

Native SwiftUI rebuild of a Czech premium-SMS transit-ticket app, plus a live
vehicle map. Personal/portfolio project — not a money-maker. The user-facing
overview, repo family table and doc links live in [README.md](README.md); this
file is the working context that isn't obvious from the code.

**Start sessions from the apps hub** (`~/prj/mobile-apps-hub`) — this repo lives one
level down, at `~/prj/mobile-apps-hub/listkomat-ios`, next to the Android, catalog and
web siblings. The hub CLAUDE.md carries the cross-app rules,
[`../docs/listkomat.md`](../docs/listkomat.md) the Lístkomat family rules, and
[`../docs/app-store-connect.md`](../docs/app-store-connect.md) the store lessons;
memory is keyed to the hub path and holds release state, GitHub/proxy
references and working rules. Never start from `~/prj` (wrong
memory store) or from inside a repo (misses the hub context and MCP configs).

## Build, test, run

The Xcode project is **generated and gitignored** — `xcodegen generate` first, or
nothing will build. `project.yml` is the source of truth for targets, versions
and build settings; never hand-edit `Listkomat.xcodeproj`.

```sh
xcodegen generate                     # required after any project.yml change / fresh clone
xcodebuild -scheme Listkomat -destination 'generic/platform=iOS Simulator' build
xcrun simctl list devices available | grep iPhone     # pick a name that actually exists
xcodebuild -scheme Listkomat -destination 'platform=iOS Simulator,name=iPhone 17' test
```

Don't paste a simulator name from memory — the installed set changes with every
Xcode release, and `xcodebuild` fails outright on a device that isn't there.
Building takes `generic/platform=iOS Simulator`, but testing needs a real device
name, so list them first.

- Targets: `Listkomat` (app), `ListkomatWidgets` (Live Activity), `ListkomatTests`,
  with shared code in `Shared/`.
- iOS 16.2 deployment target, Swift 5 language mode (bump to 6 once it builds clean).
- Team `35AS7FL468`, bundle prefix `cz.flipcom`, automatic signing.
- `Listkomat/Info.plist` is generated too — edit the `info.properties` block in
  `project.yml`. Localized Info.plist strings are authoritative in
  `Listkomat/InfoPlist.xcstrings` (cs + en); the `project.yml` values are only a
  fallback, so change both.

For anything interactive — building to a simulator, driving the UI, reading logs
— prefer the available agentic iOS tooling over hand-rolled `xcodebuild`
invocations. If a tool that would obviously help isn't installed, ask for it
rather than hand-hacking around its absence.

### Two traps when several sessions run at once

Jiri often has several Claude sessions working this repo in parallel, each in
its own `.claude/worktrees/*`. Worktrees isolate files — they do **not** isolate
these two, and both cost far more time to diagnose than to avoid:

- **The simulator is shared machine-wide.** Concurrent `xcodebuild test` runs on
  the same device kill each other's test host: `Test crashed with signal kill`
  landing on a *different* test each run, or `Early unexpected exit … never
  finished bootstrapping` with zero tests run. Pick a device no other session is
  using (prefer a `Shutdown` one over the already-booted default) and pin it.
  Re-run on a device of your own before concluding your change broke anything.
- **`git stash` is repo-global, not per-worktree.** `stash@{N}` is one shared
  stack, so a concurrent session's `pop` can apply *your* work into *its* tree
  and drop it from yours. Don't stash here: commit to your branch, or
  `git diff > patchfile`. For a clean baseline, use a throwaway worktree.

## Release

`scripts/release.sh` does preflight → version record + What's New → archive →
export → upload → submit in one shot (`--no-submit` stops after upload,
`--dry-run` after export, `--check` runs only the preflight; any other argument
exits 2). `scripts/asc_preflight.py` reports every known blocker at once before
anything is built: an unaccepted Apple agreement (GETs can't show it, so it
re-sends one unchanged age-rating answer, its only write), unanswered age-rating
questions, a missing signing key, a version or build that wasn't bumped, empty
What's New. `asc_submit.py` takes `--build <n>` (release.sh passes it), refuses
unknown arguments, and won't cancel a submission that is with Apple without
`--resubmit`. Offline tests: `python3 scripts/test_asc_scripts.py`. It needs
`xcodegen`, Xcode CLT, and an App Store Connect API key in
`~/.appstoreconnect/private_keys/` (see `scripts/asc_submit.py`).
`ASC_NOTES=<file-or-text>` attaches reviewer notes.

**"What's New" is never typed into the ASC web UI.** Write it to
`fastlane/metadata/<locale>/release_notes.txt` — `scripts/asc_new_version.py`
creates the App Store version record and uploads the notes from there, and runs
first so a missing bump fails in seconds rather than after the upload. Versions
default to `releaseType=AFTER_APPROVAL` (auto-release on approval, as every
version since 2.0); `ASC_RELEASE_TYPE=MANUAL` holds it instead. That script
refuses to edit a version already in review unless you pass `--force`.

Bump both in `project.yml` before running: `CURRENT_PROJECT_VERSION` (+1 for
every upload, must be unique) and `MARKETING_VERSION` (new user-facing version).

**Store page (since 2.8):** name, subtitle and keywords live in `fastlane/metadata/<locale>/` (cs,
en-US, en-GB) and go up with `asc_new_version.py`. Screenshots are not part of `release.sh`: after
the version record exists, `python3 scripts/asc_screenshots.py --dry-run`, then without `--dry-run`
(fills the required medium-display slot, 1206×2622 resized in memory, and replaces the 6.7" set 2.7
shipped with, or deletes it if ASC refuses that slot; en-GB reuses en-US). Recapturing them: the recipe in
`scripts/caption_screenshots.py`, then `python3 scripts/caption_screenshots.py`.

`docs/release-checklist.md` holds the human judgement around it. Two rules that
bite most often:

- **Write fresh "What's New" every release.** Never carry the previous notes
  over — describe what actually changed. House style in `docs/appstore-whatsnew-*.txt`.
- **Never cancel a build that's already in review.** Let it go through and batch
  new changes into the next version, unless the user explicitly says to swap it.

`fastlane/` is metadata + screenshots only — there is no Fastfile and no lanes.
`asc_new_version.py` pushes `release_notes.txt`, `description.txt`,
`keywords.txt` and `subtitle.txt` per locale, so **these files are the source of
truth — edit them, never the ASC web UI.** A web-UI edit is silently overwritten
on the next release (and that is exactly how the Czech subtitle and keywords
drifted before 2.5). Screenshots are still uploaded by hand.

Subtitle is product-page copy, so it only moves between submissions: while a
release is in review the script skips it with a note and the release continues.
Re-run after approval to land a subtitle change.

## Observability — deliberately minimal

No analytics, no third-party SDKs, a "Data Not Collected" privacy label, and we
keep it that way. **Xcode Organizer (Crashes + Metrics) is the entire strategy**;
check it a day or two after each release.

"Keep it simple" here means *no third-party SaaS* (Sentry, Crashlytics, etc.) —
it does **not** rule out Apple-native or free serverless infrastructure. The
Cloudflare Worker in `proxy/` is squarely within bounds.

## Services and repos

- `proxy/` — Cloudflare Worker proxying Golemio/PID open data for the Prague
  live map. Deploy with `npx --yes wrangler@4 deploy`.
- Sibling repos `listkomat-catalog` (runtime `tickets.json`) and `listkomat-web`
  (Support/Privacy URLs on GitHub Pages) are **live dependencies** — the app and
  the App Store listing point at them. Don't delete or break them.
- All under the **BugsBunny338** GitHub account. `gh` is configured with two
  accounts, so switch to `BugsBunny338` for anything here, then switch back.

## Conventions

- Push to `origin` right after committing to `main` — don't leave local-only
  commits sitting. Never auto-push work-in-progress.
- App UI language is Czech (`developmentLanguage: cs`) with English localization;
  code, comments, commit messages and PRs are English.
- `gws` and the `/whats-new` skill are **Alaigned-only tooling** — the @mensa.cz
  account spans several unrelated contexts. Never reach for them here.
