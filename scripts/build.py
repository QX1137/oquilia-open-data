#!/usr/bin/env python3
"""Build this month's snapshot of Oquilia's open data.

Reads https://www.oquilia.com/data/archive.json (the datasets cleared for a
permanent copy, and the ones left out and why), downloads each dataset's CSV
and JSON exactly as the site serves them, and rewrites data/, datapackage.json,
README.md, CITATION.cff and .zenodo.json for the snapshot date. It also adds
the snapshot to snapshots.json with no DOI yet; record_doi.py fills that in
once Zenodo has minted it.

It refuses to write anything (exit 1) when a file looks wrong, because a
Zenodo copy can never be withdrawn: a download that fails or does not parse,
a CSV whose rows do not match its JSON, a PAN-shaped token that is not one of
the site's printed examples, or any mention of a name the site holds back.

Standard library only. Usage: python3 scripts/build.py [--date YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.request
from pathlib import Path

SITE = "https://www.oquilia.com"
MANIFEST_URL = f"{SITE}/data/archive.json"
REPO = "https://github.com/QX1137/oquilia-open-data"
CONCEPT_DOI = "10.5281/zenodo.24686235"
ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# The site's validator allows these five, which only ever appear as printed examples.
PAN_EXAMPLES = {"ABCDE1234F", "XXXXX1234X", "ABCXX1234X", "AABCZ1234H", "ABCPK1234L"}
PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[0-9]{4}[A-Za-z](?![A-Za-z0-9])")
# Names the site holds back from publication (the owner's standing instructions).
HELD_NAMES = re.compile(r"morepen", re.IGNORECASE)


class Refuse(Exception):
    pass


def ist_today() -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date().isoformat()


def fetch(url: str) -> bytes:
    if not url.startswith(f"{SITE}/"):
        raise Refuse(f"not an oquilia.com address: {url}")
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "oquilia-open-data-snapshot/1.0 (+https://github.com/QX1137/oquilia-open-data)"})
            with urllib.request.urlopen(req, timeout=90) as r:
                if r.status != 200:
                    raise Refuse(f"{url}: HTTP {r.status}")
                return r.read()
        except Exception as e:  # network blips: retry, then refuse
            last = e
            time.sleep(5 * (attempt + 1))
    raise Refuse(f"{url}: {last}")


def check_text(name: str, text: str) -> None:
    for m in PAN.finditer(text):
        if m.group(0).upper() not in PAN_EXAMPLES:
            raise Refuse(f"{name}: a PAN-shaped token at character {m.start()}")
    if HELD_NAMES.search(text):
        raise Refuse(f"{name}: mentions a name the site holds back")


def citation_date(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B')} {d.year}"


def build(date: str) -> dict:
    manifest = json.loads(fetch(MANIFEST_URL))
    datasets = manifest.get("datasets")
    held = manifest.get("held_out")
    if not isinstance(datasets, list) or not datasets or not isinstance(held, list):
        raise Refuse("archive.json has no dataset list")
    if manifest.get("concept_doi") != CONCEPT_DOI or manifest.get("repository") != REPO:
        raise Refuse("archive.json names another archive")

    files: dict[str, bytes] = {}
    meta: list[dict] = []
    for d in datasets:
        slug = d.get("slug", "")
        if not SLUG.match(slug) or d.get("csv") != f"{SITE}/data/{slug}.csv" or d.get("json") != f"{SITE}/data/{slug}.json":
            raise Refuse(f"archive.json: an entry that does not fit: {slug!r}")
        csv_bytes, json_bytes = fetch(d["csv"]), fetch(d["json"])
        doc = json.loads(json_bytes)
        rows, columns = doc.get("rows"), doc.get("columns")
        if not isinstance(rows, list) or not isinstance(columns, list) or not columns:
            raise Refuse(f"{slug}.json: no rows or columns")
        table = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"), newline="")))
        names = [c.get("name") for c in columns]
        if not table or table[0] != names:
            raise Refuse(f"{slug}.csv: the header is not the JSON's columns")
        if len(table) - 1 != len(rows):
            raise Refuse(f"{slug}: {len(table) - 1} CSV rows, {len(rows)} JSON rows")
        for name, b in ((f"{slug}.csv", csv_bytes), (f"{slug}.json", json_bytes)):
            check_text(name, b.decode("utf-8"))
        files[f"{slug}.csv"], files[f"{slug}.json"] = csv_bytes, json_bytes
        meta.append({"slug": slug, "page": d.get("page", ""), "doc": doc, "rows": len(rows)})

    for h in held:
        if not SLUG.match(h.get("slug", "")) or not isinstance(h.get("label"), str) or not isinstance(h.get("reason"), str):
            raise Refuse("archive.json: a held-out entry that does not fit")
        check_text("held_out", h["label"] + " " + h["reason"])

    # Everything checked: now write.
    if DATA.exists():
        shutil.rmtree(DATA)
    DATA.mkdir()
    for name, b in files.items():
        (DATA / name).write_bytes(b)

    meta.sort(key=lambda m: m["doc"].get("title", m["slug"]).lower())
    total_rows = sum(m["rows"] for m in meta)
    sha = {name: hashlib.sha256(b).hexdigest() for name, b in sorted(files.items())}

    package = {
        "name": "oquilia-open-data",
        "title": "Oquilia open data",
        "version": date,
        "homepage": f"{SITE}/research",
        "licenses": [{"name": "CC-BY-4.0", "path": "https://creativecommons.org/licenses/by/4.0/", "title": "Creative Commons Attribution 4.0"}],
        "contributors": [{"title": "Oquilia", "path": SITE, "role": "publisher"}],
        "resources": [
            {
                "name": m["slug"],
                "path": f"data/{m['slug']}.csv",
                "format": "csv",
                "mediatype": "text/csv",
                "title": m["doc"].get("title", m["slug"]),
                "hash": f"sha256:{sha[m['slug'] + '.csv']}",
                "sources": [{"title": s.get("title", ""), "path": s.get("url", "")} for s in m["doc"].get("sources", [])],
                "schema": {"fields": [{"name": c.get("name"), "description": c.get("description", "")} for c in m["doc"]["columns"]]},
            }
            for m in meta
        ],
    }
    (ROOT / "datapackage.json").write_text(json.dumps(package, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    table_rows = []
    for m in meta:
        doc, slug = m["doc"], m["slug"]
        page = m["page"].removeprefix(SITE) or "/"
        cell = lambda s: str(s).replace("|", "\\|")
        table_rows.append(
            f"| {cell(doc.get('title', slug))} | {m['rows']} | {doc.get('lastUpdated') or 'not stated'} | {doc.get('temporalCoverage') or 'not stated'} "
            f"| [{page}]({SITE}{page}) | [csv](data/{slug}.csv), [json](data/{slug}.json) |"
        )
    held_lines = [f"- `{h['slug']}` ({h['label']}): not copied, because {h['reason']}. It stays available on {SITE}/data/{h['slug']}.csv." for h in held]
    readme = f"""# Oquilia open data

Snapshot of {date}. Every dataset that [Oquilia]({SITE}) publishes as an open download and has cleared for a permanent copy, copied here exactly as the site serves it, so that a fixed version can be cited. A new snapshot is made on the 1st of each month and archived on Zenodo with its own DOI; the DOI https://doi.org/{CONCEPT_DOI} always leads to the latest one.

Each dataset is built from official records (court orders, regulators, ministries, Parliament answers and international bodies). The JSON file of each dataset lists its sources, its notes and the meaning of every column.

## Licence and credit

CC BY 4.0 (see LICENSE). Credit: Oquilia, with a link to the dataset's page. Where a dataset includes data first published by someone else under an open licence, its JSON file carries the credit that licence requires.

## How to cite

Cite the dataset and this snapshot's date, for example:

> Oquilia. ({date[:4]}). *<dataset title>* [Data set]. Snapshot {date}. {SITE}/data/<slug>.csv

Ready-made citations for every dataset and for each snapshot's DOI (plain text and BibTeX) are on {SITE}/research.

## Datasets in this snapshot

{len(meta)} datasets, {total_rows:,} rows.

| Dataset | Rows | Last updated | Coverage | Page | Files |
|---|---|---|---|---|---|
{chr(10).join(table_rows)}

## Not in this snapshot

A permanent copy cannot be withdrawn, so a dataset that names individuals, or one whose source has not yet allowed reproduction, is kept on the site only.

{chr(10).join(held_lines) if held_lines else "Nothing: every dataset is in this snapshot."}

## Corrections

If a figure is wrong, send the correcting document to editor@oquilia.com. Corrections supported by a document are made on the site's page with a note of what changed and when, and appear in the next snapshot.

## Files and checksums

SHA-256 of each file as downloaded from the site on the snapshot date:

{chr(10).join(f"- `data/{name}` {digest}" for name, digest in sha.items())}
"""
    (ROOT / "README.md").write_text(readme, encoding="utf-8")

    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    cff = re.sub(r'^version: ".*"$', f'version: "{date}"', cff, flags=re.M)
    cff = re.sub(r'^date-released: ".*"$', f'date-released: "{date}"', cff, flags=re.M)
    (ROOT / "CITATION.cff").write_text(cff, encoding="utf-8")

    zen = json.loads((ROOT / ".zenodo.json").read_text(encoding="utf-8"))
    zen["title"] = f"Oquilia open data (snapshot {date})"
    zen["version"] = date
    (ROOT / ".zenodo.json").write_text(json.dumps(zen, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    snaps_path = ROOT / "snapshots.json"
    snaps = json.loads(snaps_path.read_text(encoding="utf-8")) if snaps_path.exists() else {"snapshots": []}
    entry = {
        "date": date,
        "versionDoi": None,
        "conceptDoi": CONCEPT_DOI,
        "releaseUrl": f"{REPO}/releases/tag/v{date.replace('-', '.')}",
        "datasets": len(meta),
        "rows": total_rows,
        "heldOut": [{"slug": h["slug"], "label": h["label"], "reason": h["reason"]} for h in held],
    }
    kept = [s for s in snaps["snapshots"] if s.get("date") != date]
    old = next((s for s in snaps["snapshots"] if s.get("date") == date), None)
    if old and old.get("versionDoi"):
        entry["versionDoi"] = old["versionDoi"]
    snaps["snapshots"] = sorted(kept + [entry], key=lambda s: s["date"], reverse=True)
    snaps_path.write_text(json.dumps(snaps, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {"date": date, "datasets": len(meta), "rows": total_rows, "held_out": len(held), "title": f"Snapshot {citation_date(date)}"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=ist_today())
    args = ap.parse_args()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", args.date):
        print("--date must be YYYY-MM-DD", file=sys.stderr)
        return 2
    try:
        summary = build(args.date)
    except Refuse as e:
        print(f"REFUSED, nothing written: {e}", file=sys.stderr)
        return 1
    print(json.dumps(summary))
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            for k, v in summary.items():
                f.write(f"{k}={v}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
