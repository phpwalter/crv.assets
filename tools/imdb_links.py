# /// script
# requires-python = ">=3.11"
# dependencies = ["requests>=2.32", "pillow>=11"]   # pillow: the shared Api helper imports it
# ///
"""IMDb links for people, found through Wikidata and set through the crv.api server.

    uv run tools/imdb_links.py                    match everyone; write the reports; change nothing
    uv run tools/imdb_links.py --apply            ... and set the confident matches
    uv run tools/imdb_links.py --apply-review _reports/imdb-review-<date>.csv
                                                  set the rows you marked y in the review file
    uv run tools/imdb_links.py --person mandel-kramer   one person (any of the above)

Each person's name is looked up in Wikidata, among people (not companies or characters) with an
IMDb ID, by their main name and their other names, so "Don MacLaughlin" also finds an entry
labelled "Don McLaughlin". A match is CONFIDENT only when:
  * we have a birth or death year and exactly one candidate agrees with every year we have
    (to within a year), or
  * we have no years, there is exactly one person of that name with an IMDb ID at all, they are
    listed under that very name (not only under another name), their occupation fits what the
    person did in radio (an actor or announcer must be a performer, a writer a writer, ...), and
    they were born 1860-1950.
Anything else with candidates goes to the REVIEW file, one row per candidate; put y in the
approve column of the right one and run --apply-review. No candidate: nothing is written.

Setting a match stores two ids on the person: imdb (nm...) and wikidata (Q...), the evidence for
it. Both show as links on their page. A person who already has an IMDb id is left alone. Needs
CRV_API_URL and CRV_API_KEY (read and write scopes, tied to your user) in the environment or
tools/.env. Reports go to _reports/.
"""
from __future__ import annotations

import argparse
import unicodedata
import csv
import datetime as dt
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from episode_images import Api, load_env  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "_reports"
WDQS = "https://query.wikidata.org/sparql"
AGENT = "ClassicRadioVault/1.0 (crv.assets tools/imdb_links.py; matching old-time radio people to IMDb)"
BATCH = 40

# Occupations that fit each kind of radio credit (crv.credit_role codes).
PERFORMING = ("actor", "actress", "voice", "radio", "announcer", "broadcaster", "presenter", "host",
              "comedian", "entertainer", "singer", "vocalist", "narrator", "performer", "vaudevillian",
              "impressionist", "disc jockey", "television personality")
WRITING = ("writer", "screenwriter", "playwright", "dramatist", "author", "novelist", "poet",
           "journalist", "lyricist", "librettist")
MUSIC = ("composer", "musician", "conductor", "bandleader", "lyricist", "singer", "organist", "pianist")
MAKING = ("director", "producer", "sound", "engineer")
KIND_OF = {"actor": PERFORMING, "announcer": PERFORMING, "narrator": PERFORMING, "host": PERFORMING,
           "writer": WRITING, "adapter": WRITING, "author": WRITING,
           "music": MUSIC, "director": MAKING, "producer": MAKING, "sound_effects": MAKING}
FITS = PERFORMING + WRITING + MUSIC + MAKING
ERA = (1860, 1950)


@dataclass
class Candidate:
    qid: str
    label: str
    imdb: str
    birth: int | None = None
    death: int | None = None
    occupations: list[str] = field(default_factory=list)
    description: str = ""


@dataclass
class Result:
    status: str            # confident | review | none
    reason: str
    chosen: Candidate | None = None
    candidates: list[Candidate] = field(default_factory=list)


def year(value) -> int | None:
    """1916 from "1916-03-12", "1916-03-12T00:00:00Z" or the API's {"date": ..., "precision": ...}."""
    if isinstance(value, dict):
        value = value.get("date")
    m = re.match(r"^\s*(-?\d{4})", str(value or ""))
    return int(m.group(1)) if m else None


def near(a: int | None, b: int | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= 1


def fits(c: Candidate, roles=()) -> bool:
    """Does the candidate's occupation fit what the person did in radio (any radio work if unknown)?"""
    jobs = " ".join(c.occupations).lower() + " " + c.description.lower()
    words = [w for r in roles for w in KIND_OF.get(r, ())] or FITS
    return any(k in jobs for k in words)


def same_name(a: str, b: str) -> bool:
    """Equal apart from case, accents and punctuation: "M R James" = "M. R. James"."""
    n = lambda t: re.sub(r"[^a-z0-9]+", " ", unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()).strip()
    return n(a) == n(b)


def classify(born: int | None, died: int | None, cands: list[Candidate], name: str | None = None, roles=()) -> Result:
    """Decide one person's match from their years, name and radio roles, and the Wikidata candidates."""
    cands = list({c.qid: c for c in cands}.values())
    if not cands:
        return Result("none", "no one of that name with an IMDb id in Wikidata")
    if born or died:
        agree = [c for c in cands
                 if (not born or near(born, c.birth)) and (not died or near(died, c.death))]
        if len(agree) == 1:
            known = " and ".join(x for x in (born and f"born {born}", died and f"died {died}") if x)
            return Result("confident", f"{known} agree", agree[0], cands)
        why = "several candidates agree with the years" if agree else "no candidate's years agree"
        return Result("review", why, None, cands)
    if len(cands) > 1:
        return Result("review", f"{len(cands)} people of that name have IMDb ids; no years to tell them apart", None, cands)
    c = cands[0]
    if name and not same_name(c.label, name):
        return Result("review", f"found only under another name ({c.label})", None, cands)
    if not fits(c, roles):
        what = "/".join(sorted(roles)) or "radio"
        return Result("review", f"the only candidate's occupation does not fit their {what} work", None, cands)
    if c.birth is None:
        return Result("review", "the only candidate has no birth date to check the era", None, cands)
    if not (ERA[0] <= c.birth <= ERA[1]):
        return Result("review", f"the only candidate was born {c.birth}, outside {ERA[0]}-{ERA[1]}", None, cands)
    return Result("confident", "the only person of that name with an IMDb id; occupation and era fit", c, cands)


# ---------------------------------------------------------------- Wikidata

QUERY = """
SELECT ?name ?item ?itemLabel ?itemDescription ?imdb ?birth ?death
       (GROUP_CONCAT(DISTINCT ?occLabel; SEPARATOR="|") AS ?jobs) WHERE {
  VALUES ?name { %s }
  { ?item rdfs:label ?name } UNION { ?item skos:altLabel ?name }
  ?item wdt:P31 wd:Q5 ; wdt:P345 ?imdb .
  FILTER(STRSTARTS(?imdb, "nm"))
  OPTIONAL { ?item wdt:P569 ?birth }
  OPTIONAL { ?item wdt:P570 ?death }
  OPTIONAL { ?item wdt:P106 ?occ . ?occ rdfs:label ?occLabel . FILTER(LANG(?occLabel) = "en") }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}
GROUP BY ?name ?item ?itemLabel ?itemDescription ?imdb ?birth ?death
"""


def literal(name: str) -> str:
    esc = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{esc}"@en "{esc}"@mul'


def wikidata(names: list[str], http: requests.Session) -> dict[str, list[Candidate]]:
    """name -> candidates (people with an IMDb id whose label or other name is exactly that name)."""
    out: dict[str, dict[str, Candidate]] = {n: {} for n in names}
    for i in range(0, len(names), BATCH):
        chunk = names[i:i + BATCH]
        q = QUERY % " ".join(literal(n) for n in chunk)
        for attempt in range(4):
            r = http.post(WDQS, data={"query": q, "format": "json"}, timeout=120,
                          headers={"User-Agent": AGENT, "Accept": "application/sparql-results+json"})
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(int(r.headers.get("Retry-After", "10")))
                continue
            r.raise_for_status()
            break
        for b in r.json()["results"]["bindings"]:
            name = b["name"]["value"]
            qid = b["item"]["value"].rsplit("/", 1)[-1]
            c = out.setdefault(name, {}).get(qid) or Candidate(
                qid, b.get("itemLabel", {}).get("value", ""), b["imdb"]["value"],
                year(b.get("birth", {}).get("value")), year(b.get("death", {}).get("value")),
                [], b.get("itemDescription", {}).get("value", ""))
            c.occupations = sorted(set(c.occupations) | {j for j in b.get("jobs", {}).get("value", "").split("|") if j})
            out[name][qid] = c
        time.sleep(1)   # be polite to the public query service
        print(f"  Wikidata: {min(i + BATCH, len(names))}/{len(names)} names", flush=True)
    return {n: list(c.values()) for n, c in out.items()}


# ---------------------------------------------------------------- API

def set_ids(api: Api, slug: str, c: Candidate, note: str) -> list[str]:
    """Set imdb and wikidata on a person; returns problems (empty when all went in)."""
    problems = []
    for source, ext in (("imdb", c.imdb), ("wikidata", c.qid)):
        r = api.http.put(f"{api.url}/people/{slug}/identifiers/{source}",
                         json={"external_id": ext, "notes": note}, timeout=60)
        if r.status_code not in (200, 201):
            problems.append(f"{source} {ext}: {r.status_code} {Api._message(r)}")
    return problems


def people(api: Api, only: str | None) -> list[dict]:
    everyone = api._all("/people", 1000)
    return [p for p in everyone if not only or p["slug"] == only]


def detail(api: Api, slug: str) -> dict:
    return api._get(f"/people/{slug}")["data"]


def roles_of(d: dict) -> set[str]:
    """The kinds of radio credit a person has: {"actor", "writer", ...}."""
    return {c.get("role_code") for c in (d.get("show_credits") or []) + (d.get("episode_credits") or []) if c.get("role_code")}


def has_imdb(d: dict) -> bool:
    return any(l.get("source") == "imdb" for l in (d.get("links") or []))


# ---------------------------------------------------------------- reports

FIELDS = ["approve", "status", "person", "name", "our_born", "our_died", "reason",
          "qid", "label", "imdb", "born", "died", "occupations", "description", "wikidata_url", "imdb_url"]


def rows_for(p: dict, res: Result) -> list[dict]:
    base = {"approve": "", "status": res.status, "person": p["slug"], "name": p["name"],
            "our_born": year(p.get("born")) or "", "our_died": year(p.get("died")) or "", "reason": res.reason}
    show = [res.chosen] if res.chosen else res.candidates
    if not show:
        return [base]
    return [{**base, "qid": c.qid, "label": c.label, "imdb": c.imdb, "born": c.birth or "", "died": c.death or "",
             "occupations": "; ".join(c.occupations), "description": c.description,
             "wikidata_url": f"https://www.wikidata.org/wiki/{c.qid}", "imdb_url": f"https://www.imdb.com/name/{c.imdb}/"}
            for c in show]


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as f:   # BOM: opens cleanly in Excel
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def apply_review(api: Api, path: Path) -> int:
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("approve", "").strip().lower() in ("y", "yes", "x")]
    done = 0
    for r in rows:
        c = Candidate(r["qid"], r["label"], r["imdb"])
        problems = set_ids(api, r["person"], c, "Wikidata match, approved by hand")
        print(f"  {r['person']}: {c.imdb} / {c.qid} " + ("set" if not problems else "FAILED: " + "; ".join(problems)))
        done += not problems
    print(f"\n{done} of {len(rows)} approved rows set.")
    return 0 if done == len(rows) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Match people to IMDb through Wikidata.")
    ap.add_argument("--apply", action="store_true", help="set the confident matches")
    ap.add_argument("--apply-review", type=Path, metavar="CSV", help="set the rows marked y in a review file")
    ap.add_argument("--person", help="one person (their slug)")
    a = ap.parse_args(argv)

    env = load_env()
    api = Api(env.get("CRV_API_URL", "http://localhost:8081/v1"), env["CRV_API_KEY"])
    if a.apply_review:
        return apply_review(api, a.apply_review)

    everyone = people(api, a.person)
    print(f"{len(everyone)} people; asking Wikidata ...")
    http = requests.Session()
    found = wikidata(sorted({p["name"] for p in everyone if p.get("name")}), http)

    stamp = f"{dt.datetime.now():%Y%m%d-%H%M}"
    confident, review, none, applied, skipped, failed = [], [], [], 0, 0, []
    print("Checking each candidate against the person's radio work ...")
    for p in everyone:
        cands = found.get(p["name"], [])
        d = detail(api, p["slug"]) if cands else {}
        res = classify(year(p.get("born")), year(p.get("died")), cands, p["name"], roles_of(d))
        rows = rows_for(p, res)
        {"confident": confident, "review": review, "none": none}[res.status].extend(rows)
        if a.apply and res.status == "confident":
            if has_imdb(d):
                skipped += 1
                continue
            problems = set_ids(api, p["slug"], res.chosen, f"Wikidata match: {res.reason}")
            if problems:
                failed.append(f"{p['slug']}: " + "; ".join(problems))
            else:
                applied += 1

    write_csv(REPORTS / f"imdb-confident-{stamp}.csv", confident)
    write_csv(REPORTS / f"imdb-review-{stamp}.csv", review)
    people_in = lambda rows: len({r["person"] for r in rows})
    print(f"\nConfident: {people_in(confident)}   Review: {people_in(review)}   No candidate: {people_in(none)}")
    print(f"Reports: _reports/imdb-confident-{stamp}.csv, _reports/imdb-review-{stamp}.csv")
    if a.apply:
        print(f"Set: {applied}   Already had IMDb: {skipped}   Failed: {len(failed)}")
        for f in failed:
            print(f"  {f}")
    else:
        print("Nothing changed. Run with --apply to set the confident matches.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
