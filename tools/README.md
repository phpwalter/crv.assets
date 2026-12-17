# Tools

## portraits.py: cast portrait intake

Adds cast portraits to `crv` and files them in `people/<folder_name>/`.

### Use

1. Drop PNG portraits into `people/_inbox/`, named:

   ```
   Family.Given.Middle.Suffix [tags] #id (n).png
   ```

2. Preview (changes nothing): `uv run tools/portraits.py --dry-run`
3. Run: `uv run tools/portraits.py`
4. Look in `people/_review/` for anything that needs you; each file has a `.txt` note.
5. Commit the new files in `crv.assets`, then rebuild the site.

`uv` installs the two libraries the script needs (Pillow, psycopg) in its own environment the first time.

### Naming

Dots separate the parts; spaces inside a part are kept.

| Filename | Given | Middle | Family | Suffix |
|---|---|---|---|---|
| `De Camp.Harris.png` | Harris | | De Camp | |
| `Offerman.George.Jr.png` | George | | Offerman | Jr. |
| `Offerman.George.Martin.Jr.png` | George | Martin | Offerman | Jr. |
| `Kerrigan.J.M.png` | J | M | Kerrigan | |
| `Watt.Billie Lou.png` | Billie Lou | | Watt | |

- First part: family name. Second: given name. A last part of Jr, Sr, II, III or IV is the suffix (typed without the period). Anything between is the middle name.
- No periods inside names: initials are separate parts.
- A part typed all in lowercase gets capital first letters; anything else is kept as typed.

Tags (optional, in any order):

| Tag | Effect |
|---|---|
| `[primary]` | Make this the person's main portrait (the old one becomes an extra) |
| `[replace]` | Replace the person's primary portrait (see below) |
| `[replace=e91baf18]` | Replace that portrait: its image id, or the first 4+ characters of it |
| `[1948]` / `[c1948]` | Year the photo was taken (`c` = circa) |
| `#312` | This person ID, when two people share a name |
| ` (2)` | Ignored (Windows adds it to copies) |

### What happens to each file

1. Checked: a real PNG, 8-bit, at least 150 px on each side.
2. Name parsed.
3. Converted to **lossless WebP**: not cropped, resized or retouched; every pixel is verified identical. A 300 px thumbnail is made alongside.
4. Duplicates (an image already stored, or twice in the inbox) go to review.
5. Person found by exact name, alias or merged name (`api.match_person`):
   - one match: the portrait is added;
   - two or more: review (add `#id`);
   - none, but a close name exists (`api.find_person` ≥ 0.5): review, with suggestions;
   - none and nothing close: a new person is created (`api.add_person`).
6. Saved as `people/<folder_name>/<image_id>.webp` and `<image_id>.thumb.webp`, then recorded with `api.add_person_portrait` (public domain; first portrait or `[primary]` becomes primary; the person's page is queued for rebuilding).
7. The original PNG is moved, untouched, to `people/_done/<date>/`.

### Replacing a portrait

`Gregg.Virginia [replace].png` swaps the picture in place:

- The new image **keeps the old image's id**, so its file is still `people/<folder>/<image_id>.webp` and every link to it stays valid. Primary status and order don't change (add `[primary]` to make a replaced extra the main one).
- The old files (image and thumbnail) move to `people/_removed/<folder>/<image_id>.webp`. If that name is already taken by an earlier replacement, ` (2)` is added.
- The database record is updated (`api.replace_person_portrait`). The old size and checksum are noted in the image's notes. A year tag replaces the year; without one the old year is kept.
- Goes to review instead when the person has no primary portrait, the id matches none or several of their portraits, the person isn't found, or the current file isn't in `crv.assets` yet.

A report is printed and saved in `people/_reports/`. `_inbox`, `_review`, `_done` and `_reports` are not committed.

### Requirements

- The `crv.db` migrations `V0001__person_portraits.sql` and `V0002__replace_person_portrait.sql` applied.
- Database login: local `crv` as `root`/`root` by default. To use another, set `CRV_DSN` or pass `--dsn "host=... dbname=crv user=... password=..."`.
- Changes are recorded as `--user` (default `walter`).

### Tests

```
uv run --with pillow --with requests --with pytest pytest tools/
```

## episode_images.py: episode art through the API

Adds one image per episode from a folder of PNGs named by episode number
(`0045.png`, `595.png`). It works through the crv.api server like any other client.

```powershell
uv run tools/episode_images.py --show cbs-radio-mystery-theater --from "L:/path/to/episodes" --dry-run
uv run tools/episode_images.py --show cbs-radio-mystery-theater --from "L:/path/to/episodes"
```

For each file it finds the episode by show and number, skips episodes that already
have an image (`--force` to add another), converts the PNG to **lossless WebP** and
checks every pixel against the original, then uploads it to
`POST /v1/episodes/{id}/images`. The API stores it unchanged as
`shows/<genre>/<show>/episodes/<image_id>.webp` (in the show's art folder) and records it
with the caption "Illustration for “Title”, Show episode N", credit "AI-generated artwork"
and rights "original". The source folder is only read.

Options: `--only 1-50,77`, `--workers 4`, `--credit`, `--rights`.
Settings (environment or `tools/.env`, not committed): `CRV_API_URL`, `CRV_API_KEY`
(read + write scopes, tied to your user). Reports go to `_reports/`.

Episode masters are tracked with Git LFS (`shows/**/episodes/*.webp`).

## character_portraits.py: character portrait intake

Character portraits are filed by show, in that show's art folder:
`shows/<genre>/<show>/characters/<character-slug>_<image-id>.webp` (one per character).

### Use
1. Drop PNG portraits into the show's inbox, `shows/<genre>/<show>/characters/_inbox/`, named after
   the character: `Captain Bart Friday.png` (underscores are fine: `Skip_Turner.png`).
2. Preview (changes nothing): `uv run tools/character_portraits.py --dry-run` (add `--show <slug>` for one show)
3. Run: `uv run tools/character_portraits.py`
4. Anything that needs you is in `characters/_review/`, with a `.txt` note (no such character, or two match).
5. Commit the new files in `crv.assets`, then rebuild the show's pages (crv.gen).

### What it does
- Finds the character among the show's characters (`GET /v1/shows/{show}/characters`), ignoring case, spaces, underscores and punctuation.
- Converts the PNG to lossless WebP and checks every pixel against the original: nothing is cropped, resized or retouched.
- Uploads it with `POST /v1/characters/{id}/portrait` as original artwork, credit "AI-generated artwork". The API files and records it; a new portrait replaces the character's old one (the old record is switched off, its file removed; git keeps it).
- Moves the original PNG, untouched, to `characters/_done/<date>/`.

Needs `CRV_API_URL` and `CRV_API_KEY` (read and write scopes, tied to your user) in the environment or `tools/.env`, like `episode_images.py`. The crv.db migration `V0019__character_portraits.sql` must be applied.

## show_cards.py: show card art

1. Drop new art straight into the show's folder as `card.png`, `card2.png`, ... (any of
   `.png`, `.webp`, `.jpg`): `shows/<genre>/<show>/card.png`.
2. Preview (changes nothing): `uv run tools/show_cards.py --dry-run` (add `--show <slug>` for one show)
3. Run: `uv run tools/show_cards.py`, or right-click `rebuild-cards.ps1` > Run with PowerShell,
   which also commits the cards on a new branch and rebuilds the site.

The shape decides the name, not the file name: wide (2:1 or wider, normally 2114x744) becomes
`<show>-card-mobile.<ext>`, anything else (normally 1408x1117) `<show>-card.<ext>`. Files are only
renamed, never altered. The card being replaced (any format) is removed; git keeps it. Two new
files of one kind in a folder, or a taller-than-wide one, are left alone and reported, as is a
`feature/feature.json` that names a replaced file. Cards edited in place under their proper name
are listed: a rebuild picks them up.

## imdb_links.py: IMDb links through Wikidata

1. Match (changes nothing): `uv run tools/imdb_links.py`, which writes
   `_reports/imdb-confident-<date>.csv` and `_reports/imdb-review-<date>.csv`.
2. Set the confident matches: `uv run tools/imdb_links.py --apply`
3. Open the review file, put `y` in the approve column of the right candidate, then
   `uv run tools/imdb_links.py --apply-review _reports/imdb-review-<date>.csv`

A match is confident only when our birth/death years single out one candidate, or (with no
years) when exactly one person of that name has an IMDb id and their occupation and era fit
radio. Each match stores the IMDb id and the Wikidata id on the person (through
`PUT /v1/people/{slug}/identifiers/{source}`); both show as links on their page. People who
already have an IMDb id are left alone. `--person <slug>` does one person.
