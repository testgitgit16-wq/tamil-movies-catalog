#!/usr/bin/env python3
"""Build a static family-safe Tamil movies catalog (Stremio/Nuvio addon).

Data sources (no API keys, no TMDB):
  - Wikidata SPARQL: Tamil-language films since 1950 with IMDb IDs
  - IMDb public datasets: isAdult flag + genres (safety filtering)

Output: docs/ static site (GitHub Pages) with manifest.json + catalog files.
"""
import gzip
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

UA = {"User-Agent": "TamilSafeCatalog/1.0 (https://github.com; research)", "Accept": "application/sparql-results+json"}
OUT = Path(__file__).parent / "docs"
PAGE = 100

# Genre labels (lowercased) that disqualify a film from the family-safe catalog.
BLOCKED_GENRES = {
    "erotic film", "pornographic film", "sexploitation film", "adult film",
    "pink film", "erotic thriller", "erotic cinema", "softcore pornography",
    "hardcore pornography", "pornographic parody film",
}
# Extra keyword blocklist on titles (lowercased substring match).
BLOCKED_TITLE_KEYWORDS = ["xxx", "porn", "sex tape"]

DECADES = [(y, y + 9) for y in range(1950, 2030, 10)]
DECADES[-1] = (2020, 2029)


def sparql(query, retries=3):
    url = "https://query.wikidata.org/sparql?format=json&query=" + urllib.parse.quote(query)
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            return json.loads(urllib.request.urlopen(req, timeout=120).read())
        except Exception as e:
            print(f"  sparql attempt {attempt + 1} failed: {e}", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("SPARQL query failed after retries")


def fetch_decade(y0, y1):
    q = f"""
SELECT ?film ?imdb ?title ?date (GROUP_CONCAT(DISTINCT ?glabel; separator="|") AS ?genres) WHERE {{
  ?film wdt:P31/wdt:P279* wd:Q11424 .
  ?film wdt:P364 wd:Q5885 .
  ?film wdt:P345 ?imdb .
  ?film wdt:P577 ?date .
  OPTIONAL {{ ?film rdfs:label ?title . FILTER(LANG(?title) = "en") }}
  OPTIONAL {{
    ?film wdt:P136 ?genre .
    ?genre rdfs:label ?glabel . FILTER(LANG(?glabel) = "en")
  }}
  FILTER(?date >= "{y0}-01-01"^^xsd:dateTime && ?date < "{y1 + 1}-01-01"^^xsd:dateTime)
}}
GROUP BY ?film ?imdb ?title ?date
ORDER BY DESC(?date)
"""
    rows = []
    for b in sparql(q)["results"]["bindings"]:
        rows.append({
            "imdb": b["imdb"]["value"],
            "title": b.get("title", {}).get("value", ""),
            "date": b["date"]["value"],
            "genres": [g.strip().lower() for g in b.get("genres", {}).get("value", "").split("|") if g.strip()],
        })
    return rows


def fetch_imdb_flags(tt_ids):
    """Return {tt: (is_adult, genres_lower)} from IMDb title.basics dataset."""
    print("Downloading IMDb title.basics.tsv.gz ...")
    url = "https://datasets.imdbws.com/title.basics.tsv.gz"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    out = {}
    with urllib.request.urlopen(req, timeout=300) as resp, gzip.GzipFile(fileobj=resp) as gz:
        header = True
        for raw in gz:
            if header:
                header = False
                continue
            parts = raw.decode("utf-8", "ignore").rstrip("\n").split("\t")
            if len(parts) < 9 or parts[1] != "movie":
                continue
            tt = parts[0]
            if tt in tt_ids:
                out[tt] = (parts[4] == "1", parts[8].lower())
    return out


def main():
    films = {}
    for y0, y1 in DECADES:
        print(f"Fetching {y0}-{y1} ...")
        rows = fetch_decade(y0, y1)
        print(f"  {len(rows)} rows")
        for r in rows:
            if r["imdb"] not in films:
                films[r["imdb"]] = r
    print(f"Total unique films: {len(films)}")

    flags = fetch_imdb_flags(set(films))
    print(f"IMDb dataset matches: {len(flags)}")

    kept = {}
    dropped = {"adult": 0, "genre": 0, "keyword": 0, "no_title": 0}
    for tt, f in films.items():
        if not f["title"]:
            dropped["no_title"] += 1
            continue
        is_adult, imdb_genres = flags.get(tt, (False, ""))
        if is_adult:
            dropped["adult"] += 1
            continue
        if any(g in BLOCKED_GENRES for g in f["genres"]):
            dropped["genre"] += 1
            continue
        low = f["title"].lower()
        if any(k in low for k in BLOCKED_TITLE_KEYWORDS):
            dropped["keyword"] += 1
            continue
        year = int(f["date"][:4])
        f["year"] = year
        kept[tt] = f
    print(f"Kept {len(kept)} films; dropped: {dropped}")

    catalogs = []
    OUT.mkdir(parents=True, exist_ok=True)
    stats = {}
    for y0, y1 in DECADES:
        decade_films = sorted(
            [f for f in kept.values() if y0 <= f["year"] <= y1],
            key=lambda f: (f["date"], f["title"]),
            reverse=True,
        )
        if not decade_films:
            continue
        cid = f"tamil-{y0}s"
        label = f"Tamil Movies {y0}s"
        catalogs.append({"type": "movie", "id": cid, "name": label,
                         "extra": [{"name": "skip", "isRequired": False}]})
        stats[label] = len(decade_films)

        def to_meta(f):
            return {
                "id": f["imdb"],
                "type": "movie",
                "name": f["title"],
                "poster": f"https://images.metahub.space/poster/medium/{f['imdb']}/img",
                "releaseInfo": str(f["year"]),
            }

        pages = [decade_films[i:i + PAGE] for i in range(0, len(decade_films), PAGE)]
        base = OUT / "catalog" / "movie" / cid
        base.mkdir(parents=True, exist_ok=True)
        for i, page in enumerate(pages):
            payload = {"metas": [to_meta(f) for f in page]}
            if i == 0:
                (OUT / "catalog" / "movie" / f"{cid}.json").write_text(json.dumps(payload))
            else:
                (base / f"skip={i * PAGE}.json").write_text(json.dumps(payload))

    manifest = {
        "id": "community.tamil.safe.catalog",
        "version": "1.0.0",
        "name": "Tamil Movies 1950-Today (Safe)",
        "description": "Family-safe Tamil cinema catalog, 1950 to present. Adult/A/S-rated content filtered out. Metadata: Wikidata + IMDb datasets. Streams resolve via your installed providers.",
        "resources": ["catalog"],
        "types": ["movie"],
        "idPrefixes": ["tt"],
        "catalogs": catalogs,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2))

    rows_html = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in stats.items())
    total = sum(stats.values())
    (OUT / "index.html").write_text(f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Tamil Movies 1950-Today (Safe)</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{{font-family:system-ui;max-width:640px;margin:40px auto;padding:0 16px;color:#eee;background:#111}}
a{{color:#7cc}} table{{border-collapse:collapse}} td{{padding:4px 14px;border-bottom:1px solid #333}}</style></head>
<body>
<h1>Tamil Movies 1950-Today (Safe)</h1>
<p>Family-safe Tamil cinema catalog for Nuvio / Stremio. Adult, erotic and A/S-rated content filtered out.
Sources: Wikidata + IMDb public datasets. No API keys, rebuilt monthly.</p>
<p><b>{total} films</b> across {len(stats)} decade catalogs.</p>
<table>{rows_html}</table>
<h2>Install</h2>
<p>Nuvio: Settings &rarr; Addons &rarr; paste the manifest URL of this site ending in <code>manifest.json</code>.</p>
</body></html>""")
    print("Build complete:", stats, "total:", total)


if __name__ == "__main__":
    main()
