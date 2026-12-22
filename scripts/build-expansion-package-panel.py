"""Materialize a compact, provenance-bound monthly candidate panel, offline."""
import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from packaging.utils import canonicalize_name
from little_helper.performance.package_panel import build_candidate_rows, candidate_environments
from little_helper.performance.scientific_plan import PROJECTS as SCIENCE
from little_helper.performance.serialization_plan import PROJECTS as SERIALIZATION, PYTHONS

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("metadata", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    metadata, sources = {}, []
    for project in (*SCIENCE, *SERIALIZATION):
        path = args.metadata / f"{project}.json"
        raw = path.read_bytes()
        obj = json.loads(raw)
        if canonicalize_name(obj["info"]["name"]) != canonicalize_name(project):
            raise ValueError(f"wrong PyPI project: {path}")
        metadata[project] = obj["releases"]
        sources.append(dict(project=project, url=f"https://pypi.org/pypi/{project}/json",
                            sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw),
                            file_mtime_utc=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()))
    rows = build_candidate_rows(metadata, (*SCIENCE, *SERIALIZATION), PYTHONS)
    groups = candidate_environments(rows)
    args.output.mkdir(parents=True, exist_ok=False)
    compact = [dict(package=r["package"], cutoff_exclusive_utc=r["cutoff_exclusive_utc"],
                    version=r["version"], python=r["python"], status=r["status"],
                    wheel_sha256=r["artifacts"][0]["sha256"] if r["artifacts"] else "",
                    wheel_candidates=len(r["artifacts"])) for r in rows]
    with (args.output / "monthly.csv").open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(compact[0]))
        writer.writeheader()
        writer.writerows(compact)
    with (args.output / "preferred-wheels.json").open("x") as f:
        json.dump(groups, f, indent=2)
        f.write("\n")
    manifest = dict(status="candidate_only_unverified_dependencies",
                    policy="Highest stable surviving non-yanked version before exclusive midpoint; no fallback; yanking as observed at snapshot; manylinux x86-64 glibc <=2.36; interpreter targets not historical runtime availability.",
                    inputs=sources,
                    outputs={name: hashlib.sha256((args.output/name).read_bytes()).hexdigest()
                             for name in ("monthly.csv", "preferred-wheels.json")})
    (args.output / "provenance.json").write_text(json.dumps(manifest, indent=2)+"\n")
    for project in (*SCIENCE, *SERIALIZATION):
        for python in PYTHONS:
            subset = [r for r in compact if r["package"] == project and r["python"] == python]
            print(project, python, sum(r["status"]=="wheel_candidate" for r in subset),
                  len({r["version"] for r in subset}), subset[0]["version"], subset[-1]["version"])
    print(f"{len(rows)} monthly cells; {len(groups)} distinct wheel/interpreter candidates")

if __name__ == "__main__":
    main()
