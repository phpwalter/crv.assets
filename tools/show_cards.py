# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11"]
# ///
"""Show card art: put new card files in place under their proper names.

    uv run tools/show_cards.py [--show counterspy] [--dry-run]

Drop new art straight into the show's folder, named card.png, card2.png, card1.jpg, ... :

    shows/<genre>/<show>/card.png

Each file is sorted by its shape, not its name:
  * wide (2:1 or wider, normally 2.84:1, about 2114x744)  ->  <show>-card-mobile.<ext>
  * otherwise (normally 5:4, about 1408x1117)            ->  <show>-card.<ext>
  * taller than wide (normally 3:4, about 864x1152)      ->  <show>-card-vertical.<ext>
    (a vertical card kept for future use; the site doesn't show it yet)

The file is only renamed: never resized, cropped, re-encoded or retouched. A card it replaces
(either kind, any of .png, .webp, .jpg) is removed from the folder; git keeps the old one.
Two new files of the same kind in one folder are left alone and reported. A feature/feature.json that names a replaced file by name is
reported too, since it would need the new name.

Cards you edited in place (same name, new art) need nothing from this tool; it lists them so
you can see what a rebuild will pick up. A report is printed and saved in _reports/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "_reports"

NEW_CARD = re.compile(r"^card\d*$", re.IGNORECASE)
EXTS = {".png", ".webp", ".jpg", ".jpeg"}
MOBILE_RATIO = 2.0                 # wider than this is a mobile card
USUAL = {"card": 1400, "card-mobile": 2114, "card-vertical": 864}   # usual widths, for a "smaller than usual" note


def kind_of(width: int, height: int) -> str | None:
    """'card-mobile', 'card' or 'card-vertical' (taller than wide); None without a size."""
    if not width or not height:
        return None
    ratio = width / height
    if ratio >= MOBILE_RATIO:
        return "card-mobile"
    if ratio >= 1.0:
        return "card"
    return "card-vertical"


def existing(folder: Path, slug: str, kind: str) -> list[Path]:
    """The show's current card files of one kind, any format."""
    return sorted(p for p in folder.iterdir()
                  if p.is_file() and p.suffix.lower() in EXTS and p.stem.lower() == f"{slug}-{kind}")


@dataclass
class Move:
    slug: str
    src: Path
    dst: Path
    kind: str
    size: tuple[int, int]
    replaces: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Plan:
    moves: list[Move] = field(default_factory=list)
    review: list[tuple[Path, str]] = field(default_factory=list)


def plan(root: Path, show: str | None = None) -> Plan:
    out = Plan()
    for folder in sorted(p for p in root.glob("shows/*/*") if p.is_dir()):
        slug = folder.name
        if show and slug != show:
            continue
        found: dict[str, list[Move]] = {}
        for f in sorted(folder.iterdir()):
            if not (f.is_file() and f.suffix.lower() in EXTS and NEW_CARD.match(f.stem)):
                continue
            try:
                with Image.open(f) as im:
                    size = im.size
            except Exception as e:  # unreadable image
                out.review.append((f, f"can't read it as an image ({e.__class__.__name__})"))
                continue
            kind = kind_of(*size)
            if not kind:
                out.review.append((f, f"{size[0]}x{size[1]}: no size to sort it by"))
                continue
            found.setdefault(kind, []).append(Move(slug, f, folder / f"{slug}-{kind}{f.suffix.lower()}", kind, size))
        for kind, moves in found.items():
            if len(moves) > 1:
                names = ", ".join(m.src.name for m in moves)
                for m in moves:
                    out.review.append((m.src, f"{len(moves)} new {kind} files here ({names}); keep one"))
                continue
            m = moves[0]
            m.replaces = existing(folder, slug, kind)
            if m.size[0] < USUAL[kind]:
                m.notes.append(f"{m.size[0]} px wide, smaller than the usual {USUAL[kind]}")
            gone = [p.name for p in m.replaces if p.name != m.dst.name]
            feature = folder / "feature" / "feature.json"
            if gone and feature.exists():
                text = feature.read_text(encoding="utf-8")
                for name in gone:
                    if name in text:
                        m.notes.append(f"feature/feature.json names {name}; change it to {m.dst.name}")
            out.moves.append(m)
    return out


def apply(p: Plan) -> None:
    for m in p.moves:
        for old in m.replaces:
            if old != m.dst:
                old.unlink()
        m.src.replace(m.dst)          # a rename: the bytes are not touched


def edited_in_place(root: Path, show: str | None = None) -> list[str]:
    """Card files git sees as changed under their proper names (edited art, same name)."""
    try:
        out = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v1", "--", "shows"],
                             capture_output=True, text=True, check=True).stdout
    except Exception:
        return []
    hits = []
    for line in out.splitlines():
        if not line.startswith(" M"):
            continue
        path = line[3:].strip().strip('"')
        parts = path.split("/")
        if len(parts) == 4 and re.fullmatch(rf"{re.escape(parts[2])}-card(-mobile|-vertical)?\.\w+", parts[3]):
            if not show or parts[2] == show:
                hits.append(path)
    return hits


def report(p: Plan, edited: list[str], dry: bool, root: Path) -> str:
    rel = lambda q: q.relative_to(root).as_posix()
    lines = [f"Show cards{' (DRY RUN - nothing changed)' if dry else ''} {dt.datetime.now():%Y-%m-%d %H:%M}", "=" * 60]
    if p.moves:
        lines += ["", f"{'To place' if dry else 'Placed'} ({len(p.moves)})"]
        for m in p.moves:
            lines.append(f"  {rel(m.src)}  ->  {m.dst.name}  ({m.size[0]}x{m.size[1]}, {m.kind})")
            for old in m.replaces:
                lines.append(f"      replaces {old.name}" if old != m.dst else f"      replaces the old {old.name}")
            lines += [f"      note: {n}" for n in m.notes]
    if edited:
        lines += ["", f"Edited in place ({len(edited)}): nothing to do, a rebuild picks them up"]
        lines += [f"  {e}" for e in edited]
    if p.review:
        lines += ["", f"Left alone ({len(p.review)})"]
        lines += [f"  {rel(f)}: {why}" for f, why in p.review]
    shows = sorted({m.slug for m in p.moves} | {e.split('/')[2] for e in edited})
    lines += ["", f"Totals: {len(p.moves)} placed, {len(edited)} edited in place, {len(p.review)} left alone",
              f"Shows: {', '.join(shows) if shows else 'none'}"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Put new show card art in place under its proper name.")
    ap.add_argument("--show", help="one show (its folder name, which is its slug)")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen; change nothing")
    a = ap.parse_args(argv)
    p = plan(ROOT, a.show)
    edited = edited_in_place(ROOT, a.show)
    if not a.dry_run:
        apply(p)
    text = report(p, edited, a.dry_run, ROOT)
    print(text)
    if not a.dry_run and (p.moves or p.review):
        REPORTS.mkdir(exist_ok=True)
        out = REPORTS / f"show-cards-{dt.datetime.now():%Y%m%d-%H%M%S}.txt"
        out.write_text(text + "\n", encoding="utf-8")
        print(f"\nReport saved: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
