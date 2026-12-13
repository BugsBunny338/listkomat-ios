# App Store metadata

Source of truth for App Store Connect copy (issue #2 positioning: no sign-up,
no credit, no internet, 10 cities).

`scripts/asc_new_version.py` pushes these files to ASC on every release, so
**edit them here, never in the ASC web UI** — a web-UI edit is silently
overwritten on the next release. That is how the Czech subtitle and keywords
drifted from this directory before 2.5, back when only `release_notes.txt` was
ever uploaded.

- `cs/` — Czech (primary locale)
- `en-US/` — English (added with the English localization, issue #3)
- `en-GB/` — English (U.K.), since 2.8. Czechia (and most European storefronts) index
  Czech + English (U.K.), not en-US, so this is the English listing visitors in Czechia see and
  its keywords also carry the Czech words that don't fit in `cs/keywords.txt`.

| file | ASC field | scope |
|------|-----------|-------|
| `release_notes.txt` | What's New | per version |
| `description.txt` | Description | per version |
| `keywords.txt` | Keywords | per version |
| `support_url.txt` | Support URL (required) | per version |
| `marketing_url.txt` | Marketing URL | per version |
| `name.txt` | Name (≤ 30) | product page |
| `privacy_url.txt` | Privacy Policy URL (required) | product page |
| `subtitle.txt` | Subtitle | product page |

Name and subtitle are product-page copy and only editable **between** submissions —
while a release is in review the script skips it with a note. Re-run
`asc_new_version.py` after approval to land a name/subtitle change. A locale that is new
on the product page needs `name.txt` (ASC requires it).

Screenshots: `fastlane/screenshots/` (captioned by `scripts/caption_screenshots.py`).

Constraints (checked by the script before it calls ASC): name and subtitle ≤ 30 chars,
keywords ≤ 100 chars, description ≤ 4000.

## Writing keywords

The 100 characters are the whole budget, so don't waste them:

- **No spaces after commas** — each one costs a character for nothing.
- **No multi-word phrases.** Apple combines single keywords automatically, so
  `SMS jízdenka` is 12 characters that `sms` and `jízdenka` already cover.
- **Don't repeat the app name or subtitle** — both are already indexed. `sms` is
  dropped from `cs` for exactly this reason: the subtitle is
  "SMS jízdenky bez registrace".
- Case is irrelevant to matching; lower case throughout keeps diffs readable.
