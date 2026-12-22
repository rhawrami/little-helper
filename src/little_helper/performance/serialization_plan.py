"""Metadata-only JSON serializer release candidates, not verified locks."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from .package_panel import build_candidate_rows, candidate_environments

PROJECTS = ("orjson", "ujson", "python-rapidjson", "msgspec")
PYTHONS = ("3.11.16", "3.13.0")


def build(metadata, pythons=PYTHONS):
    return build_candidate_rows(metadata, PROJECTS, pythons)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path, help="Directory of full PyPI project JSON snapshots")
    parser.add_argument("output", type=Path)
    parser.add_argument("--python", action="append", dest="pythons")
    args = parser.parse_args()
    metadata, hashes = {}, {}
    for name in PROJECTS:
        raw = (args.metadata / f"{name}.json").read_bytes()
        metadata[name] = json.loads(raw)["releases"]
        hashes[name] = hashlib.sha256(raw).hexdigest()
    rows = build(metadata, args.pythons or PYTHONS)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump({"status": "candidate_only_unverified_dependencies",
                   "metadata_sha256": hashes, "rows": rows,
                   "candidate_environments": candidate_environments(rows)}, handle, indent=2)
        handle.write("\n")
    print(f"{len(rows)} candidate calendar/interpreter rows")


if __name__ == "__main__":
    main()
