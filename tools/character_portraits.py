# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11", "requests>=2.32"]
# ///
"""Character portrait intake, through the crv.api server (never the database directly).

    uv run tools/character_portraits.py [--show adventures-by-morse] [--dry-run]

Each show has its own inbox: drop PNG portraits into

    shows/<genre>/<show>/characters/_inbox/

named after the character: "Captain Bart Friday.png" (underscores work too:
"Skip_Turner.png"). For each file:
  1. the character is found among the show's characters (GET /v1/shows/{show}/characters),
     ignoring case, spaces, underscores and punctuation;
  2. the PNG is converted to lossless WebP and every pixel is checked against the original:
     nothing is cropped, resized or retouched;
  3. it is uploaded with POST /v1/characters/{id}/portrait, which files it as
     shows/<genre>/<show>/characters/<character-slug>_<image_id>.webp and records it as
     original artwork. One portrait per character: a new one replaces the old.
  4. the original PNG is moved, untouched, to characters/_done/<date>/.

A file whose character can't be found (or matches two) goes to characters/_review/ with a .txt
note. Needs CRV_API_URL and CRV_API_KEY (read and write scopes, tied to your user) in the
environment or tools/.env. A report is printed and saved in _reports/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from episode_images import Api, ConvertError, load_env, to_lossless_webp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "_reports"
CREDIT = "AI-generated artwork"


def key(name: str) -> str:
    """Comparable form of a character name: "Dr. Julian_English" -> "dr julian english"."""
    t = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    t = re.sub(r"[_\s]+", " ", t.lower())
    t = re.sub(r"[^a-z0-9 ]", "", t)
    return re.sub(r"\s+", " ", t).strip()


def inboxes(root: Path, show: str | None = None) -> list[tuple[str, Path]]:
    """(show slug, inbox folder) for every show that has a characters/_inbox with PNGs."""
    found = []
    for inbox in sorted(root.glob("shows/*/*/characters/_inbox")):
        slug = inbox.parent.parent.name
        if show and slug != show:
            continue
        if any(p.suffix.lower() == ".png" for p in inbox.iterdir() if p.is_file()):
            found.append((slug, inbox))
    return found


def match(stem: str, characters: list[dict]) -> tuple[dict | None, list[dict]]:
    """The one character whose name matches the file name, or (None, candidates)."""
    want = key(stem)
    hits = [c for c in characters if key(c.get("name") or "") == want]
    if len(hits) == 1:
        return hits[0], []
    if hits:
        return None, hits
    near = [c for c in characters if want and (want in key(c.get("name") or "") or key(c.get("name") or "") in want)]
    return None, near


@dataclass
class Report:
    added: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def text(self, dry: bool) -> str:
        head = f"Character portrait intake{' (DRY RUN - nothing changed)' if dry else ''} {dt.datetime.now():%Y-%m-%d %H:%M}"
        out = [head, "=" * 60]
        for title, items in (("Added", self.added), ("Review", self.review), ("Errors", self.errors)):
            if items:
                out += ["", f"{title} ({len(items)})"] + [f"  {i}" for i in items]
        out += ["", f"Totals: {len(self.added)} added, {len(self.review)} review, {len(self.errors)} error"]
        return "\n".join(out)


def to_review(png: Path, note: str, dry: bool) -> None:
    if dry:
        return
    review = png.parent.parent / "_review"
    review.mkdir(exist_ok=True)
    shutil.move(str(png), review / png.name)
    (review / f"{png.stem}.txt").write_text(note + "\n", encoding="utf-8")


def run(api: Api, show: str | None, dry: bool) -> Report:
    rep = Report()
    for slug, inbox in inboxes(ROOT, show):
        characters = api._get(f"/shows/{slug}/characters")["data"]
        current = {p["character_id"]: p["file_name"] for p in api._get(f"/shows/{slug}/character-portraits")["data"]}
        for png in sorted(p for p in inbox.iterdir() if p.is_file() and p.suffix.lower() == ".png"):
            label = f"{slug}/{png.name}"
            who, others = match(png.stem, characters)
            if who is None:
                note = (f"Two or more characters are named like this: {', '.join(c['name'] for c in others)}. Rename the file to the exact name."
                        if len(others) > 1 and all(key(c['name']) == key(png.stem) for c in others)
                        else f"No {slug} character is named \"{png.stem}\"."
                        + (f" Did you mean: {', '.join(c['name'] for c in others[:5])}?" if others else ""))
                rep.review.append(f"{label}\n      {note}")
                to_review(png, note, dry)
                continue
            cid = who.get("character_id") or who.get("id")
            try:
                conv = to_lossless_webp(png)
            except (ConvertError, OSError) as e:
                rep.errors.append(f"{label}: {e}")
                continue
            replaces = f" (replaces {current[cid]})" if cid in current else ""
            if dry:
                rep.added.append(f"{label}\n      {who['name']} (#{cid}), {conv.width}x{conv.height}{replaces}")
                continue
            status, body = api.upload_to(f"/characters/{cid}/portrait", conv.webp,
                                         {"caption": who["name"], "credit": CREDIT, "rights": "original"})
            if status != 201:
                msg = (body.get("error") or {}).get("message", "")
                rep.errors.append(f"{label}: {status} {msg}")
                continue
            data = body["data"]
            done = inbox.parent / "_done" / dt.date.today().isoformat()
            done.mkdir(parents=True, exist_ok=True)
            shutil.move(str(png), done / png.name)
            rep.added.append(f"{label}\n      {who['name']} (#{cid}) -> {data['path']} ({data['width']}x{data['height']})"
                             + (f", replaced {data['replaced']}" if data.get("replaced") else ""))
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--show", help="only this show's inbox (show slug)")
    ap.add_argument("--dry-run", action="store_true", help="report what would happen; change nothing")
    args = ap.parse_args(argv)
    env = load_env()
    if not env.get("CRV_API_KEY"):
        print("CRV_API_KEY is not set (environment or tools/.env)", file=sys.stderr)
        return 2
    api = Api(env.get("CRV_API_URL", "http://localhost:8081/v1"), env["CRV_API_KEY"])
    rep = run(api, args.show, args.dry_run)
    text = rep.text(args.dry_run)
    print(text)
    if not args.dry_run:
        REPORTS.mkdir(exist_ok=True)
        f = REPORTS / f"character-portraits-{dt.datetime.now():%Y%m%d-%H%M%S}.txt"
        f.write_text(text + "\n", encoding="utf-8")
        print(f"\nReport saved: {f}")
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main())
