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
uv run --with pillow --with pytest pytest tools/
```
