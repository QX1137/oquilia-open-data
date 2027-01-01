#!/usr/bin/env python3
"""Fill in the DOI of every snapshot in snapshots.json that has none yet.

Zenodo archives each GitHub release of this repository and mints a version
DOI a few minutes later. This asks Zenodo's public API for the versions of
the archive (through the first snapshot's record, which lists them all) and
copies the DOI of the version whose number is the snapshot's date. The site
(https://www.oquilia.com/research) lists a snapshot only once it has a DOI.

Standard library only. Usage: python3 scripts/record_doi.py [--wait SECONDS]
Exit 0 always; prints what it filled in and what is still pending.
"""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIRST_RECORD = 24686236  # the 30 Nov 2026 snapshot; its versions list holds every snapshot
CONCEPT_DOI = "10.5281/zenodo.24686235"
# 25 a page: size=100 was refused (HTTP 400) on 1 Jan 2027.
VERSIONS = f"https://zenodo.org/api/records/{FIRST_RECORD}/versions?size=25&sort=version"
DOI = re.compile(r"^10\.5281/zenodo\.\d{6,10}$")


def zenodo_versions() -> dict[str, str]:
    req = urllib.request.Request(VERSIONS, headers={"User-Agent": "oquilia-open-data-snapshot/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        hits = json.load(r)["hits"]["hits"]
    out = {}
    for h in hits:
        doi = h.get("doi") or h.get("pids", {}).get("doi", {}).get("identifier")
        version = h.get("metadata", {}).get("version")
        if h.get("conceptdoi") == CONCEPT_DOI and isinstance(doi, str) and DOI.match(doi) and isinstance(version, str):
            out[version] = doi
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=0, help="keep asking for up to this many seconds while a DOI is pending")
    args = ap.parse_args()
    path = ROOT / "snapshots.json"
    snaps = json.loads(path.read_text(encoding="utf-8"))
    deadline = time.monotonic() + args.wait
    while True:
        pending = [s for s in snaps["snapshots"] if not s.get("versionDoi")]
        if not pending:
            break
        try:
            found = zenodo_versions()
        except Exception as e:
            print(f"Zenodo not reachable: {e}")
            found = {}
        for s in pending:
            if s["date"] in found:
                s["versionDoi"] = found[s["date"]]
                print(f"recorded {s['date']}: {s['versionDoi']}")
        if all(s.get("versionDoi") for s in snaps["snapshots"]) or time.monotonic() >= deadline:
            break
        time.sleep(30)
    path.write_text(json.dumps(snaps, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for s in snaps["snapshots"]:
        if not s.get("versionDoi"):
            print(f"still pending: {s['date']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
