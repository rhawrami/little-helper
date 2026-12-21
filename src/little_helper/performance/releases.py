"""Build a Python-package release census from saved PyPI responses and Git tags.

Metadata only: no installation, imports of target packages, or benchmark execution.
The snapshot's current yanking state is not a historical yanking event log.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

PROJECTS = ("pandas", "polars", "duckdb")
REPOS = ("pandas-dev/pandas", "pola-rs/polars", "duckdb/duckdb", "duckdb/duckdb-python")
CUTOFFS = ("2023-01-01", "2024-01-01", "2025-01-01", "2026-01-01", "2026-12-01")
PILOT_CUTOFFS = ("2023-01-01", "2025-01-01", "2026-12-01")
FINAL = re.compile(r"^(\d+(?:\.\d+)*)(?:\.post(\d+))?$")


def version_key(version):
    """Numeric final/post-release ordering for the observed catalog (no epochs)."""
    match = FINAL.fullmatch(version)
    if not match:
        return None
    parts = tuple(map(int, match[1].split(".")))
    # PEP 440: trailing zero components do not change the release number.
    while len(parts) > 1 and parts[-1] == 0:
        parts = parts[:-1]
    return parts, int(match[2]) + 1 if match[2] is not None else 0


def time_value(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def cutoff_time(day):
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc)


def tag_map(path):
    refs = {}
    peeled = {}
    for line in path.read_text().splitlines():
        sha, ref = line.split("\t", 1)
        if not re.fullmatch(r"[0-9a-f]{40,64}", sha) or not ref.startswith("refs/tags/"):
            raise ValueError(f"invalid tag line in {path}")
        name = ref[len("refs/tags/"):]
        if name.endswith("^{}"):
            peeled[name[:-3]] = sha
        else:
            refs[name] = sha
    return {name: {"tag": name, "tag_object": sha, "commit_candidate": peeled.get(name, sha),
                   "peeled": name in peeled}
            for name, sha in refs.items()}


def matches(tags, repo, names):
    return [{"repo": repo, **tags[repo][name]} for name in names if name in tags[repo]]


def tag_candidates(project, version, tags):
    if project == "pandas":
        return matches(tags, "pandas-dev/pandas", ["v"+version, version]), []
    if project == "polars":
        # Do not use Rust release tags (rs-*).
        return matches(tags, "pola-rs/polars", ["py-"+version, "py-polars-v"+version]), []
    core = matches(tags, "duckdb/duckdb", ["v"+version, version])
    # The client officially moved for 1.4.0; older versions used the engine repo.
    if version_key(version) and version_key(version)[0] >= (1, 4):
        return matches(tags, "duckdb/duckdb-python", ["v"+version, version]), core
    return core, core


def first_upload(files):
    return min((f["upload_time_iso_8601"] for f in files), key=time_value, default=None)


def available_files(files, cutoff):
    return [f for f in files if not f.get("yanked") and time_value(f["upload_time_iso_8601"]) < cutoff]


def wheel_rank(filename):
    """Candidate wheel tags for CPython 3.11 glibc x86-64; metadata is not a build test."""
    if not filename.endswith(".whl"):
        return None
    _, py, abi, platform = filename[:-4].rsplit("-", 3)
    if platform == "any" and abi == "none" and "py3" in py.split("."):
        return 3
    if "manylinux" not in platform or "x86_64" not in platform:
        return None
    if py == "cp311" and abi == "cp311":
        return 0
    match = re.fullmatch(r"cp3(\d+)", py)
    if abi == "abi3" and match and int(match[1]) <= 11:
        return 1
    return None


def compatible_wheels(files):
    return sorted((f for f in files if wheel_rank(f["filename"]) is not None),
                  key=lambda f: (wheel_rank(f["filename"]), f["filename"]))


def artifact(f, package, version):
    return {"package": package, "version": version, "filename": f["filename"],
            "url": f["url"], "sha256": f["digests"]["sha256"], "size_bytes": f["size"],
            "upload_utc": f["upload_time_iso_8601"], "requires_python": f.get("requires_python")}


def eligible(project, version, files, cutoff):
    # DuckDB 0.0.0 is a dev-like placeholder uploaded in 2023, not mainline.
    return (version_key(version) is not None and (project, version) != ("duckdb", "0.0.0")
            and bool(available_files(files, cutoff)))


def latest_at(project, releases, day):
    cutoff = cutoff_time(day)
    candidates = [v for v, files in releases.items() if eligible(project, v, files, cutoff)]
    return max(candidates, key=version_key) if candidates else None


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def json_read(path):
    return json.loads(path.read_text())


def csv_write(path, rows):
    with path.open("x", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def json_write(path, obj):
    with path.open("x") as out:
        json.dump(obj, out, indent=2)
        out.write("\n")


def build_catalog(metadata_dir, output_dir):
    src, out = Path(metadata_dir), Path(output_dir)
    packages = {p: json_read(src/f"{p}.json") for p in (*PROJECTS, "polars-runtime-32")}
    tags = {r: tag_map(src/(r.replace("/", "_")+".tags")) for r in REPOS}
    provenance = {}
    for p in packages:
        provenance[f"{p}.json"] = f"https://pypi.org/pypi/{p}/json"
    for r in REPOS:
        provenance[r.replace("/", "_")+".tags"] = f"git ls-remote --tags https://github.com/{r}.git"
    rows = []
    for p in PROJECTS:
        for v, fs in packages[p]["releases"].items():
            primary, engine = tag_candidates(p, v, tags)
            rows.append({
                "package": p, "version": v, "release_class": "final_or_post" if version_key(v) is not None else "other",
                "first_upload_utc": first_upload(fs), "files_at_snapshot": len(fs),
                "yanked_files": sum(bool(f.get("yanked")) for f in fs),
                "all_files_yanked": bool(fs) and all(f.get("yanked") for f in fs),
                "yank_reasons": " | ".join(sorted({f["yanked_reason"] for f in fs if f.get("yanked_reason")})),
                "requires_python_file_metadata": " | ".join(sorted({f.get("requires_python") or "[unspecified]" for f in fs})),
                "cp311_linux_candidate_wheels": len(compatible_wheels([f for f in fs if not f.get("yanked")])),
                "source_tag_candidates": " | ".join(f"{t['repo']}@{t['tag']}:{t['commit_candidate']}" for t in primary),
                "engine_tag_candidates": " | ".join(f"{t['repo']}@{t['tag']}:{t['commit_candidate']}" for t in engine),
                "notes": "placeholder; excluded from mainline" if (p, v) == ("duckdb", "0.0.0") else
                    ("no surviving files; date unavailable" if not fs else "")
            })
    rows.sort(key=lambda r: (r["package"], time_value(r["first_upload_utc"]) if r["first_upload_utc"] else datetime.max.replace(tzinfo=timezone.utc), r["version"]))
    grid = []
    for day in CUTOFFS:
        for p in PROJECTS:
            releases = packages[p]["releases"]
            v = latest_at(p, releases, day)
            if v is None:
                grid.append({"package": p, "cutoff_exclusive_utc": day, "status": "not_released"})
                continue
            primary, engine = tag_candidates(p, v, tags)
            fs = releases[v]
            candidates = compatible_wheels(available_files(fs, cutoff_time(day)))
            metadata_path = src/f"{p}-{v}.json"
            metadata = json_read(metadata_path)["info"] if metadata_path.exists() else {}
            if metadata_path.exists():
                provenance[metadata_path.name] = f"https://pypi.org/pypi/{p}/{v}/json"
            reqs = metadata.get("requires_dist") or []
            files = [artifact(candidates[0], p, v)] if candidates else []
            runtime_required = p == "polars" and any(r.startswith("polars-runtime-32==") for r in reqs)
            runtime_missing = False
            if runtime_required:
                runtime = compatible_wheels(available_files(packages["polars-runtime-32"]["releases"].get(v, []), cutoff_time(day)))
                if runtime:
                    files.append(artifact(runtime[0], "polars-runtime-32", v))
                else:
                    runtime_missing = True
            status = "metadata_candidate" if candidates and metadata and not runtime_missing else "metadata_incomplete"
            grid.append({"package": p, "version": v, "cutoff_exclusive_utc": day,
                         "pilot": day in PILOT_CUTOFFS, "first_upload_utc": first_upload(fs),
                         "status": status, "requires_python": metadata.get("requires_python"),
                         "requires_dist": reqs, "wheel_candidates": files,
                         "source_tags": primary, "engine_tags": engine})
    out.mkdir(parents=True, exist_ok=False)
    csv_write(out/"release_catalog.csv", rows)
    json_write(out/"release_grid.json", {
        "schema_version": 1, "kind": "dataframe_release_grid", "python_target": "CPython 3.11, Linux glibc x86-64",
        "rule": "Highest numeric final/post version with a surviving non-yanked file uploaded before exclusive UTC cutoff; exclude DuckDB 0.0.0 placeholder. No fallback on wheel/build failures. Yank status at retrieval, not historical status.",
        "status": "metadata_only_not_installed_or_tested",
        "cutoffs": list(CUTOFFS), "pilot_cutoffs": list(PILOT_CUTOFFS), "releases": grid})
    json_write(out/"provenance.json", {"schema_version": 1, "note": "Raw responses retained locally; file mtime is snapshot acquisition proxy. Tags are source candidates, not wheel attestations.",
        "inputs": [{"filename": name, "source": url, "sha256": file_sha(src/name),
                    "bytes": (src/name).stat().st_size,
                    "snapshot_file_mtime_utc": datetime.fromtimestamp((src/name).stat().st_mtime, timezone.utc).isoformat()}
                   for name, url in sorted(provenance.items())],
        "outputs": {n: file_sha(out/n) for n in ("release_catalog.csv", "release_grid.json")}})
    return rows, grid


def add_catalog_parser(commands):
    p = commands.add_parser("release-catalog", help="build metadata-only release catalog from saved snapshots")
    p.add_argument("--metadata-dir", required=True)
    p.add_argument("--output", required=True, help="new output directory")
    def command(args):
        rows, grid = build_catalog(args.metadata_dir, args.output)
        print(f"{len(rows)} package version records; {len(grid)} annual/freeze release candidates. No benchmarks executed.")
    p.set_defaults(fn=command)
