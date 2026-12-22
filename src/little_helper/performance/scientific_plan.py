"""Scientific release candidates from archived PyPI metadata, not locks.

No network, dependency resolution, package import, container build or timings.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path

from .package_panel import (PLATFORMS, stable, select_version, wheel_candidates,
                            build_candidate_rows)

PROJECTS = ("numpy", "scipy", "scikit-learn")

def build(metadata, pythons):
    return build_candidate_rows(metadata, PROJECTS, pythons)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("metadata",type=Path,help="directory of full PyPI project JSON snapshots")
    ap.add_argument("output",type=Path)
    ap.add_argument("--python",action="append",dest="pythons")
    a=ap.parse_args()
    metadata={}; hashes={}
    for p in PROJECTS:
        raw=(a.metadata/f"{p}.json").read_bytes()
        obj=json.loads(raw)
        metadata[p]=obj["releases"];hashes[p]=hashlib.sha256(raw).hexdigest()
    rows=build(metadata,a.pythons or ["3.11.16","3.13.0"])
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open("x") as f:
        json.dump(dict(status="candidate_only_unverified_dependencies",metadata_sha256=hashes,rows=rows),f,indent=2)
        f.write("\n")
    print(f"{len(rows)} candidate calendar/interpreter rows")
if __name__=="__main__":main()
