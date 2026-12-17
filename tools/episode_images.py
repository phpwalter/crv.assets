# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=11", "requests>=2.32"]
# ///
"""Episode art intake, through the crv.api server (never the database directly).

    uv run tools/episode_images.py --show cbs-radio-mystery-theater --from "L:/path/to/episodes" [--dry-run]

The folder holds one PNG per episode, named by episode number: 0045.png, 595.png, 1399.png.
For each file:
  1. the episode is found by show and number (GET /v1/shows/{show}/episodes);
  2. episodes that already have an image are skipped (unless --force);
  3. the PNG is converted to lossless WebP and every pixel is checked against the
     original: nothing is cropped, resized or retouched;
  4. it is uploaded with POST /v1/episodes/{id}/images, which files it as
     shows/<genre>/<show>/episodes/<image_id>.webp in crv.assets and records it.

The source folder is only read; nothing in it is moved or changed.

Needs CRV_API_URL and CRV_API_KEY (a key with the read and write scopes, tied to your
user) in the environment or in tools/.env. A report is printed and saved in _reports/.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "_reports"
NAME = re.compile(r"^(\d{1,5})\.png$", re.IGNORECASE)


# ---------------------------------------------------------------- settings

def load_env() -> dict[str, str]:
    env = dict(os.environ)
    f = Path(__file__).with_name(".env")
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*?)\s*$", line)
            if m and m.group(1) not in os.environ:
                env[m.group(1)] = m.group(2).strip('"')
    return env


# ---------------------------------------------------------------- files

def episode_number(path: Path) -> int | None:
    """0045.png -> 45; anything else -> None."""
    m = NAME.match(path.name)
    return int(m.group(1)) if m else None


@dataclass
class Converted:
    webp: bytes
    width: int
    height: int


class ConvertError(Exception):
    pass


def to_lossless_webp(path: Path) -> Converted:
    """PNG -> lossless WebP, verified pixel for pixel. The image is never altered."""
    with Image.open(path) as im:
        if im.format != "PNG":
            raise ConvertError(f"not a PNG ({im.format})")
        if getattr(im, "n_frames", 1) > 1:
            raise ConvertError("animated PNG")
        if im.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            raise ConvertError(f"unsupported colour mode {im.mode} (16-bit?)")
        alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        src = im.convert("RGBA" if alpha else "RGB")      # WebP has no grayscale or palette modes
        out = io.BytesIO()
        params = {"lossless": True, "exact": True, "method": 4, "quality": 100}
        if im.info.get("icc_profile"):
            params["icc_profile"] = im.info["icc_profile"]
        src.save(out, "WEBP", **params)
    data = out.getvalue()
    with Image.open(io.BytesIO(data)) as back:
        if back.size != src.size or back.convert(src.mode).tobytes() != src.tobytes():
            raise ConvertError("WebP pixels differ from the PNG")
    return Converted(data, src.width, src.height)


def _convert_job(path_str: str) -> tuple[str, Converted | None, str | None]:
    try:
        return path_str, to_lossless_webp(Path(path_str)), None
    except Exception as e:  # reported per file
        return path_str, None, str(e)


# ---------------------------------------------------------------- API

class Api:
    def __init__(self, url: str, key: str, session: requests.Session | None = None):
        self.url = url.rstrip("/")
        self.http = session or requests.Session()
        self.http.headers.update({"X-API-Key": key, "Accept": "application/json"})

    def _get(self, path: str) -> dict:
        r = self.http.get(self.url + path, timeout=120)
        if r.status_code == 429:
            time.sleep(int(r.headers.get("Retry-After", "5")))
            return self._get(path)
        if r.status_code != 200:
            raise RuntimeError(f"GET {path}: {r.status_code} {self._message(r)}")
        return r.json()

    def _all(self, path: str, page: int) -> list[dict]:
        sep = "&" if "?" in path else "?"
        items, offset = [], 0
        while offset is not None:
            body = self._get(f"{path}{sep}limit={page}&offset={offset}")
            items += body["data"]
            offset = body.get("meta", {}).get("next_offset")
        return items

    def episodes(self, show: str) -> list[dict]:
        return self._all(f"/shows/{show}/episodes?sort=number", 1000)

    def episodes_with_images(self, show: str) -> set[int]:
        full = self._all(f"/shows/{show}/episodes?detail=full", 500)
        return {e["episode_id"] for e in full if e.get("images")}

    def upload(self, episode_id: int, webp: bytes, fields: dict) -> tuple[int, dict]:
        return self.upload_to(f"/episodes/{episode_id}/images", webp, fields)

    def upload_to(self, path: str, webp: bytes, fields: dict) -> tuple[int, dict]:
        """POST a WebP as multipart field "image" (retrying on 429); returns (status, JSON body)."""
        for attempt in range(4):
            r = self.http.post(f"{self.url}{path}",
                               files={"image": ("art.webp", webp, "image/webp")}, data=fields, timeout=300)
            if r.status_code == 429 and attempt < 3:
                time.sleep(int(r.headers.get("Retry-After", "5")))
                continue
            try:
                return r.status_code, r.json()
            except ValueError:
                return r.status_code, {"error": {"message": r.text[:200]}}
        return r.status_code, {}

    @staticmethod
    def _message(r) -> str:
        try:
            return r.json()["error"]["message"]
        except Exception:
            return r.text[:200]


# ---------------------------------------------------------------- run

def caption_for(title: str | None, number: int, show_title: str) -> str:
    if title and title.lower() != "unknown":
        return f"Illustration for “{title}”, {show_title} episode {number}"
    return f"Illustration for {show_title} episode {number}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Add episode art through the crv API.")
    ap.add_argument("--show", required=True, help="show slug, e.g. cbs-radio-mystery-theater")
    ap.add_argument("--from", dest="source", required=True, help="folder of <episode number>.png files")
    ap.add_argument("--dry-run", action="store_true", help="convert and check, upload nothing")
    ap.add_argument("--force", action="store_true", help="also add art to episodes that already have an image")
    ap.add_argument("--only", help="episode numbers, e.g. 1-50 or 45,46,47")
    ap.add_argument("--credit", default="AI-generated artwork")
    ap.add_argument("--rights", default="original")
    ap.add_argument("--workers", type=int, default=4, help="conversions in parallel")
    args = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")

    env = load_env()
    url, key = env.get("CRV_API_URL", "http://localhost:8081/v1"), env.get("CRV_API_KEY", "")
    if not key:
        print("Set CRV_API_KEY (read + write scopes, tied to your user) in tools/.env or the environment.")
        return 2
    api = Api(url, key)

    source = Path(args.source)
    files = sorted((p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".png"), key=lambda p: (episode_number(p) or 10**9, p.name))
    wanted = parse_only(args.only)

    episodes = {e["episode_number"]: e for e in api.episodes(args.show) if e.get("episode_number") is not None}
    has_image = set() if args.force else api.episodes_with_images(args.show)
    show_title = api._get(f"/shows/{args.show}")["data"]["title"]

    results: list[tuple[str, str, str]] = []      # (file, status, detail)
    todo: list[tuple[Path, dict]] = []
    seen: dict[int, str] = {}
    for p in files:
        n = episode_number(p)
        if n is None:
            results.append((p.name, "skipped", "name is not an episode number"))
            continue
        if wanted and n not in wanted:
            continue
        if n in seen:
            results.append((p.name, "review", f"same episode number as {seen[n]}"))
            continue
        seen[n] = p.name
        ep = episodes.get(n)
        if not ep:
            results.append((p.name, "review", f"no episode {n} in {args.show}"))
        elif ep["id"] in has_image:
            results.append((p.name, "skipped", f"episode {n} already has an image"))
        else:
            todo.append((p, ep))

    started = time.time()
    done = 0
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for (p, ep), (_, conv, err) in zip(todo, pool.map(_convert_job, [str(p) for p, _ in todo], chunksize=4)):
            n = ep["episode_number"]
            if err:
                results.append((p.name, "review", f"episode {n}: {err}"))
                continue
            if args.dry_run:
                results.append((p.name, "would add", f"episode {n} {ep['title'] or ''} ({conv.width}x{conv.height}, {len(conv.webp) // 1024} KB lossless)"))
            else:
                status, body = api.upload(ep["id"], conv.webp, {
                    "caption": caption_for(ep.get("title"), n, show_title),
                    "credit": args.credit, "rights": args.rights,
                })
                if status == 201:
                    d = body["data"]
                    results.append((p.name, "added", f"episode {n} -> {d['path']} ({d['bytes'] // 1024} KB)"))
                elif status == 409:
                    results.append((p.name, "skipped", f"episode {n}: this image is already stored"))
                else:
                    results.append((p.name, "error", f"episode {n}: {status} {body.get('error', {}).get('message', '')}"))
            done += 1
            if done % 50 == 0:
                rate = done / max(time.time() - started, 0.1)
                print(f"  {done}/{len(todo)} ({rate:.1f}/s, about {int((len(todo) - done) / max(rate, 0.01))}s left)", flush=True)

    report = render(args, results, time.time() - started)
    print(report)
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"episode-art-{args.show}-{dt.datetime.now():%Y%m%d-%H%M%S}.txt").write_text(report, encoding="utf-8")
    return 1 if any(s == "error" for _, s, _ in results) else 0


def parse_only(spec: str | None) -> set[int]:
    if not spec:
        return set()
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part))
    return out


def render(args, results, seconds: float) -> str:
    counts: dict[str, int] = {}
    for _, s, _ in results:
        counts[s] = counts.get(s, 0) + 1
    lines = [f"Episode art for {args.show}{' (DRY RUN - nothing uploaded)' if args.dry_run else ''} "
             f"{dt.datetime.now():%Y-%m-%d %H:%M}", "=" * 60]
    for status in ("error", "review", "added", "would add", "skipped"):
        rows = [(f, d) for f, s, d in results if s == status]
        if not rows:
            continue
        lines.append(f"\n{status.capitalize()} ({len(rows)})")
        shown = rows if status in ("error", "review") or len(rows) <= 20 else rows[:10] + [("…", f"and {len(rows) - 10} more")]
        lines += [f"  {f}: {d}" for f, d in shown]
    lines.append("\nTotals: " + ", ".join(f"{v} {k}" for k, v in counts.items()) + f"  ({seconds:.0f}s)")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
