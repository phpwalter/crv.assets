# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11", "psycopg[binary]>=3.2"]
# ///
"""
Cast portrait intake for the Classic Radio Vault.

Drop PNG portraits into crv.assets/people/_inbox/, named

    Family.Given.Middle.Suffix [tags] #id (n).png

and run

    uv run tools/portraits.py            (process the inbox)
    uv run tools/portraits.py --dry-run  (show what would happen; change nothing)

For each file the script:
  1. checks it is a real PNG that can be stored as lossless WebP;
  2. parses the name (dots separate the parts; spaces inside a part are kept);
  3. finds the person by exact name, alias or merged name (api.match_person),
     creating a new person when nothing matches or comes close (api.add_person);
  4. converts it to lossless WebP (every pixel identical, verified) and makes a
     300px thumbnail, saved as people/<folder_name>/<image_id>.webp and
     <image_id>.thumb.webp;
  5. records it (api.add_person_portrait: image row, person link, primary,
     rebuild queue);
  6. moves the original PNG to _done/, untouched.

Anything uncertain (a close-but-not-exact name, two people with the same name,
a name that can't be parsed, a duplicate image) goes to _review/ with a note.

Tags: [replace] puts the new picture in place of the primary portrait (same
image id; the old files move to people/_removed/<folder>/), [replace=<id>]
does the same for one particular portrait; [primary] makes it the main portrait; [1948] or [c1948] records the year
the photo was taken (c = circa); #312 picks a person by ID when two share a
name; " (2)" from Windows' copy-naming is ignored.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import os
import re
import shutil
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageOps

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parent.parent          # crv.assets
PEOPLE = REPO_ROOT / "people"
INBOX, REVIEW, DONE, REPORTS, REMOVED = (PEOPLE / d for d in ("_inbox", "_review", "_done", "_reports", "_removed"))

# Local development login. Set CRV_DSN (or pass --dsn) to use a different one.
DEFAULT_DSN = os.environ.get("CRV_DSN", "host=localhost port=5432 dbname=crv user=root password=root")
DEFAULT_USER = "walter"
THUMB_BOX = 300               # thumbnails fit inside 300 x 300, like the existing ones
MIN_SIDE = 150                # smaller images go to review
FUZZY_MIN = 0.5               # api.find_person score at which a near-miss is held for review
RIGHTS = "public_domain"

# Last part of the name that counts as a suffix. ("V" is left out: it is far
# more often a middle initial.)
SUFFIXES = {"jr": "Jr.", "sr": "Sr.", "ii": "II", "iii": "III", "iv": "IV"}
NAME_PART = re.compile(r"^[^\W\d_]+(?:[ '’-][^\W\d_]+)*$")   # letters, spaces, ' and -


# ---------------------------------------------------------------------------
# Filename parsing
# ---------------------------------------------------------------------------
class ParseError(ValueError):
    pass


@dataclass
class ParsedName:
    family: str
    given: str
    middle: str | None = None
    suffix: str | None = None
    primary: bool = False
    year: int | None = None
    circa: bool = False
    person_id: int | None = None
    replace: bool = False             # [replace] / [replace=<image id or its start>]
    replace_id: str | None = None

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.given, self.middle, self.family, self.suffix) if p)


def _tidy(part: str) -> str:
    """Collapse spaces; capitalise words typed all in lowercase (martin -> Martin)."""
    part = re.sub(r"\s+", " ", part).strip()
    if part and part == part.lower():
        part = " ".join(w[:1].upper() + w[1:] for w in part.split(" "))
    return part


def parse_filename(filename: str) -> ParsedName:
    stem = Path(filename).stem if filename.lower().endswith(".png") else filename
    tags = re.findall(r"\[([^\]]*)\]", stem)
    stem = re.sub(r"\[[^\]]*\]", " ", stem)

    person_id = None
    m = re.search(r"#\s*(\d+)", stem)
    if m:
        person_id = int(m.group(1))
        stem = stem[:m.start()] + " " + stem[m.end():]
    stem = re.sub(r"\(\s*\d+\s*\)", " ", stem)                  # Windows "(2)" copies

    primary, year, circa, replace, replace_id = False, None, False, False, None
    for raw in tags:
        tag = raw.strip().lower()
        rm = re.fullmatch(r"replace(?:\s*=\s*([0-9a-f-]+))?", tag)
        if tag == "primary":
            primary = True
        elif rm:
            replace, replace_id = True, rm.group(1)
            if replace_id is not None and len(replace_id.replace("-", "")) < 4:
                raise ParseError(f"[{raw}]: give at least the first 4 characters of the image id")
        elif re.fullmatch(r"c?\d{4}", tag):
            circa, year = tag.startswith("c"), int(tag.lstrip("c"))
            if not 1850 <= year <= 2100:
                raise ParseError(f"year [{raw}] is outside 1850-2100")
        else:
            raise ParseError(f"unknown tag [{raw}] (use [primary], [replace], [replace=<id>], [1948] or [c1948])")

    parts = [_tidy(p) for p in stem.split(".")]
    parts = [p for p in parts if p]
    if len(parts) < 2:
        raise ParseError("need at least Family.Given")
    for p in parts:
        if not NAME_PART.match(p):
            raise ParseError(f'"{p}" has characters a name can\'t contain')

    suffix = None
    if len(parts) >= 3 and parts[-1].lower() in SUFFIXES:
        suffix = SUFFIXES[parts.pop().lower()]
    if len(parts) >= 3 and parts[-1].lower().rstrip(".") in ("esq", "md", "phd"):
        raise ParseError(f'"{parts[-1]}" isn\'t on the suffix list ({", ".join(SUFFIXES.values())})')

    family, given, *middle = parts
    return ParsedName(family=family, given=given, middle=" ".join(middle) or None, suffix=suffix,
                      primary=primary, year=year, circa=circa, person_id=person_id,
                      replace=replace, replace_id=replace_id)


# ---------------------------------------------------------------------------
# Image conversion: lossless WebP, verified pixel for pixel
# ---------------------------------------------------------------------------
class ImageError(ValueError):
    pass


@dataclass
class Converted:
    webp: bytes
    thumb: bytes
    width: int
    height: int
    sha256: str


def convert(png_path: Path) -> Converted:
    try:
        with Image.open(png_path) as probe:
            probe.verify()
        img = Image.open(png_path)
        img.load()
    except Exception as e:  # noqa: BLE001 - any decoding problem means "not a usable PNG"
        raise ImageError(f"not a readable PNG ({e})") from e
    if img.format != "PNG":
        raise ImageError(f"file is {img.format}, not PNG")
    if img.mode in ("I", "I;16", "I;16B", "F") or img.info.get("bits", 8) > 8:
        raise ImageError("16-bit PNGs can't be stored as WebP without changing them; save as 8-bit")
    if min(img.size) < MIN_SIDE:
        raise ImageError(f"only {img.width}x{img.height}; at least {MIN_SIDE}px on each side expected")
    if getattr(img, "n_frames", 1) > 1:
        raise ImageError("animated PNGs aren't supported")

    # WebP stores RGB or RGBA. Palette, grey and grey+alpha PNGs become RGB(A)
    # with the same colours; nothing is cropped, resized or retouched.
    has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info) \
        or (img.mode in ("RGB", "L") and "transparency" in img.info)
    pixels = img.convert("RGBA" if has_alpha else "RGB")

    extra = {k: img.info[k] for k in ("icc_profile", "exif") if img.info.get(k)}
    buf = io.BytesIO()
    pixels.save(buf, "WEBP", lossless=True, quality=100, method=6, exact=True, **extra)
    webp = buf.getvalue()

    # Verify: decode the WebP and compare every pixel with the original.
    with Image.open(io.BytesIO(webp)) as check:
        back = check.convert(pixels.mode)
        if back.size != pixels.size or back.tobytes() != pixels.tobytes():
            raise ImageError("lossless WebP did not reproduce the image exactly; left unchanged")

    thumb_img = ImageOps.contain(pixels, (THUMB_BOX, THUMB_BOX), Image.Resampling.LANCZOS)
    tbuf = io.BytesIO()
    thumb_img.save(tbuf, "WEBP", quality=82, method=6, **({"icc_profile": extra["icc_profile"]} if "icc_profile" in extra else {}))

    return Converted(webp=webp, thumb=tbuf.getvalue(), width=pixels.width, height=pixels.height,
                     sha256=hashlib.sha256(webp).hexdigest())


# ---------------------------------------------------------------------------
# Processing
# ---------------------------------------------------------------------------
@dataclass
class Outcome:
    file: str
    status: str                 # added | replaced | new person | review | error
    detail: str
    person: str = ""
    suggestions: list[str] = field(default_factory=list)


def unique_path(folder: Path, name: str) -> Path:
    p = folder / name
    n = 2
    while p.exists():
        p = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return p


def to_review(png: Path, reason: str, suggestions: list[str], dry: bool) -> None:
    if dry:
        return
    REVIEW.mkdir(parents=True, exist_ok=True)
    dest = unique_path(REVIEW, png.name)
    shutil.move(png, dest)
    note = [f"File:   {png.name}", f"Reason: {reason}"]
    if suggestions:
        note += ["", "Did you mean:"] + [f"  {s}" for s in suggestions]
    note += ["", "Fix the name and move the PNG back to _inbox, or delete this file and the PNG."]
    dest.with_suffix(dest.suffix + ".txt").write_text("\n".join(note) + "\n", encoding="utf-8")


def process(png: Path, conn, dry: bool, seen: dict[str, str]) -> Outcome:
    name = png.name
    try:
        parsed = parse_filename(name)
    except ParseError as e:
        to_review(png, f"name can't be read: {e}", [], dry)
        return Outcome(name, "review", f"name can't be read: {e}")

    try:
        conv = convert(png)
    except ImageError as e:
        to_review(png, str(e), [], dry)
        return Outcome(name, "review", str(e))

    # Duplicates: already stored, or twice in this batch.
    if conv.sha256 in seen:
        to_review(png, f"same image as {seen[conv.sha256]} in this batch", [], dry)
        return Outcome(name, "review", f"duplicate of {seen[conv.sha256]}")
    dup = conn.execute("select image_id, owner_name from api.find_image_by_checksum(%s)", (conv.sha256,)).fetchone()
    if dup:
        to_review(png, f"already stored as {dup[0]} ({dup[1] or 'no owner'})", [], dry)
        return Outcome(name, "review", f"already stored ({dup[1] or 'no owner'})")
    seen[conv.sha256] = name

    # Who is it?
    full = parsed.full_name
    matches = conn.execute("select person_id, full_name, folder_name, matched_on from api.match_person(%s)",
                           (full,)).fetchall()
    if parsed.person_id is not None:
        chosen = [m for m in matches if m[0] == parsed.person_id]
        if not chosen:
            to_review(png, f"#{parsed.person_id} is not a person named {full}", [f"#{m[0]} {m[1]}" for m in matches], dry)
            return Outcome(name, "review", f"#{parsed.person_id} doesn't match the name {full}")
        matches = chosen
    if len(matches) > 1:
        sugg = [f"{m[1]} - add #{m[0]} to the filename" for m in matches]
        to_review(png, f"{len(matches)} people match {full}", sugg, dry)
        return Outcome(name, "review", f"{len(matches)} people named {full}", suggestions=sugg)

    new_person = False
    if matches:
        person_id, person_name, folder, matched_on = matches[0]
    elif parsed.replace:
        to_review(png, f"[replace]: no one named {full} to replace a portrait for", [], dry)
        return Outcome(name, "review", f"[replace]: no person named {full}")
    else:
        near = conn.execute("select person_id, primary_name, matched_name, score from api.find_person(%s, %s::real)",
                            (full, FUZZY_MIN)).fetchall()
        if near:
            sugg = [f"{n[1]} (#{n[0]}, {n[3]:.2f}{'' if n[2] == n[1] else ', as ' + n[2]})" for n in near[:5]]
            to_review(png, f"no exact match for {full}, but close names exist", sugg, dry)
            return Outcome(name, "review", f"close to {near[0][1]} - not added", suggestions=sugg)
        new_person, matched_on = True, "new person"
        if dry:
            person_id, person_name, folder = None, full, "(set by database)"
        else:
            person_id, person_name, folder = conn.execute(
                "select person_id, full_name, folder_name from api.add_person(%s, %s, %s, %s, %s)",
                (parsed.given, parsed.middle, parsed.family, parsed.suffix, f"Added from portrait {name}")).fetchone()

    if parsed.replace:
        return replace(png, parsed, conv, conn, dry, person_id, person_name, folder, matched_on)

    image_id = uuid.uuid4()
    file_name = f"{image_id}.webp"
    if dry:
        role = "primary" if parsed.primary else "primary if first, else extra"
        return Outcome(name, "new person" if new_person else "added",
                       f"-> people/{folder}/{file_name} ({conv.width}x{conv.height}, {role}; {matched_on})", person_name)

    target = PEOPLE / folder
    target.mkdir(parents=True, exist_ok=True)
    main_path, thumb_path = target / file_name, target / f"{image_id}.thumb.webp"
    try:
        main_path.write_bytes(conv.webp)
        thumb_path.write_bytes(conv.thumb)
        is_primary, order = conn.execute(
            "select is_primary, sort_order from api.add_person_portrait("
            "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::smallint, %s, %s, %s)",
            (person_id, image_id, file_name, "image/webp", conv.width, conv.height, len(conv.webp), conv.sha256,
             parsed.primary, parsed.year, parsed.circa, RIGHTS, f"From {name}")).fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        main_path.unlink(missing_ok=True)
        thumb_path.unlink(missing_ok=True)
        raise

    day = DONE / dt.date.today().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    shutil.move(png, unique_path(day, name))
    role = "primary" if is_primary else f"extra #{order}"
    return Outcome(name, "new person" if new_person else "added",
                   f"people/{folder}/{file_name} ({conv.width}x{conv.height}, {role}; {matched_on})",
                   f"{person_name} (#{person_id})")


def replace(png: Path, parsed: ParsedName, conv: Converted, conn, dry: bool,
            person_id: int, person_name: str, folder: str, matched_on: str) -> Outcome:
    """New picture on an existing image id. The old files go to _removed/<folder>/."""
    name = png.name
    rows = conn.execute("select image_id, file_name, thumb_file_name, is_primary, sort_order "
                        "from api.person_portraits(%s)", (person_id,)).fetchall()
    listing = [f"{r[0]} ({'primary' if r[3] else f'extra #{r[4]}'})" for r in rows]
    if parsed.replace_id is None:
        target = [r for r in rows if r[3]]
        what = "primary portrait"
    else:
        want = parsed.replace_id.replace("-", "")
        target = [r for r in rows if str(r[0]).replace("-", "").startswith(want)]
        what = f"portrait {parsed.replace_id}"
    if len(target) != 1:
        why = f"{person_name} has no {what}" if not target else f"{len(target)} portraits start with {parsed.replace_id}"
        to_review(png, f"[replace]: {why}", listing, dry)
        return Outcome(name, "review", f"[replace]: {why}", suggestions=listing)
    image_id, file_name, thumb_name, was_primary, order = target[0]

    target_dir = PEOPLE / folder
    old_main, old_thumb = target_dir / file_name, target_dir / thumb_name
    if not old_main.exists():
        why = f"the current file people/{folder}/{file_name} isn't in crv.assets yet"
        to_review(png, f"[replace]: {why}", [], dry)
        return Outcome(name, "review", f"[replace]: {why}")

    new_name = f"{image_id}.webp"
    role = "primary" if (was_primary or parsed.primary) else f"extra #{order}"
    if dry:
        return Outcome(name, "replaced",
                       f"people/{folder}/{new_name} ({conv.width}x{conv.height}, {role}; old file to "
                       f"_removed/{folder}/; {matched_on})", person_name)

    removed_dir = REMOVED / folder
    removed_dir.mkdir(parents=True, exist_ok=True)
    moved: list[tuple[Path, Path]] = []
    new_main, new_thumb = target_dir / new_name, target_dir / f"{image_id}.thumb.webp"
    try:
        for old in (old_main, old_thumb):
            if old.exists():
                dest = unique_path(removed_dir, old.name)
                shutil.move(old, dest)
                moved.append((old, dest))
        new_main.write_bytes(conv.webp)
        new_thumb.write_bytes(conv.thumb)
        is_primary, order = conn.execute(
            "select is_primary, sort_order from api.replace_person_portrait("
            "%s, %s, %s, %s, %s, %s, %s, %s, %s::smallint, %s, %s)",
            (person_id, image_id, "image/webp", conv.width, conv.height, len(conv.webp), conv.sha256,
             parsed.primary, parsed.year, parsed.circa if parsed.year else None, f"From {name}")).fetchone()
        conn.commit()
    except Exception:
        conn.rollback()
        new_main.unlink(missing_ok=True)
        new_thumb.unlink(missing_ok=True)
        for old, dest in moved:
            shutil.move(dest, old)
        raise

    day = DONE / dt.date.today().isoformat()
    day.mkdir(parents=True, exist_ok=True)
    shutil.move(png, unique_path(day, name))
    role = "primary" if is_primary else f"extra #{order}"
    return Outcome(name, "replaced",
                   f"people/{folder}/{new_name} ({conv.width}x{conv.height}, {role}; "
                   f"old file in _removed/{folder}/)", f"{person_name} (#{person_id})")


def begin(conn, username: str) -> None:
    """Attribute this transaction's changes to the user (crv.require_user)."""
    row = conn.execute("select user_id from crv.app_user where username = %s and is_active", (username,)).fetchone()
    if not row:
        sys.exit(f"Unknown or inactive user {username!r} in crv.app_user")
    conn.execute("select set_config('crv.user_id', %s, true)", (str(row[0]),))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Add cast portraits from people/_inbox to crv.")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen; change nothing")
    ap.add_argument("--dsn", default=DEFAULT_DSN, help="database connection (default: local crv as root, or CRV_DSN)")
    ap.add_argument("--user", default=DEFAULT_USER, help=f"crv.app_user to record changes as (default: {DEFAULT_USER})")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")      # never crash on a console that can't show a name

    import psycopg

    for d in (INBOX, REVIEW, DONE, REPORTS):
        d.mkdir(parents=True, exist_ok=True)
    # Plain names before Windows "(2)" copies, so a copy is the one flagged as a duplicate.
    def order(p: Path):
        plain = re.sub(r"\s*\(\s*\d+\s*\)", "", p.name).lower()
        return (plain, p.name != re.sub(r"\s*\(\s*\d+\s*\)", "", p.name), p.name.lower())
    pngs = sorted((p for p in INBOX.iterdir() if p.is_file() and p.suffix.lower() == ".png"), key=order)
    if not pngs:
        print(f"Nothing to do: no PNG files in {INBOX}")
        return 0

    outcomes: list[Outcome] = []
    seen: dict[str, str] = {}
    with psycopg.connect(args.dsn) as conn:
        for png in pngs:
            begin(conn, args.user)
            try:
                outcomes.append(process(png, conn, args.dry_run, seen))
            except Exception as e:  # noqa: BLE001 - report and carry on with the next file
                conn.rollback()
                outcomes.append(Outcome(png.name, "error", f"{type(e).__name__}: {e}"))
            if args.dry_run:
                conn.rollback()

    # Report
    title = f"Portrait intake {'(DRY RUN - nothing changed) ' if args.dry_run else ''}{dt.datetime.now():%Y-%m-%d %H:%M}"
    lines = [title, "=" * len(title), ""]
    for label, keys in (("Added", ("added",)), ("Replaced", ("replaced",)), ("New people", ("new person",)), ("Needs review", ("review",)), ("Errors", ("error",))):
        group = [o for o in outcomes if o.status in keys]
        if not group:
            continue
        lines.append(f"{label} ({len(group)})")
        for o in group:
            lines.append(f"  {o.file}")
            if o.person:
                lines.append(f"      {o.person}")
            lines.append(f"      {o.detail}")
            lines += [f"        - {s}" for s in o.suggestions]
        lines.append("")
    counts = {s: sum(o.status == s for o in outcomes) for s in ("added", "replaced", "new person", "review", "error")}
    lines.append("Totals: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
    report = "\n".join(lines)
    print(report)
    if not args.dry_run:
        out = REPORTS / f"portraits-{dt.datetime.now():%Y%m%d-%H%M%S}.txt"
        out.write_text(report + "\n", encoding="utf-8")
        print(f"\nReport saved: {out}")
        if counts["added"] or counts["replaced"] or counts["new person"]:
            print("Next: commit the new files in crv.assets, then rebuild the site (crv.gen).")
    return 1 if counts["error"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
