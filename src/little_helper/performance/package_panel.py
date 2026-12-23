"""Shared historical package selection from archived PyPI metadata, not locks.

No network, dependency resolution, package import, container build or timings.
"""
from __future__ import annotations

from packaging.specifiers import SpecifierSet
from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import parse_wheel_filename
from packaging.version import Version, InvalidVersion

from .monthly_panel import midpoint_cutoffs
from .releases import artifact, available_files, cutoff_time

# glibc 2.36 is a candidate floor; actual future image identity must be frozen.
PLATFORMS=tuple(f"manylinux_2_{n}_x86_64" for n in range(36,4,-1))+(
    "manylinux2014_x86_64","manylinux2010_x86_64","manylinux1_x86_64")

def stable(v):
    try:
        x=Version(v)
    except InvalidVersion:
        return False
    return not (x.is_prerelease or x.is_devrelease or x.local is not None)

def select_version(releases,cutoff):
    valid=[v for v,files in releases.items() if stable(v) and available_files(files,cutoff)]
    return max(valid,key=Version,default=None)

def wheel_candidates(files,cutoff,python,platforms=PLATFORMS):
    ver=Version(python)
    pair=ver.release[:2]
    tags=list(cpython_tags(pair,platforms=platforms))+list(compatible_tags(pair,interpreter=f"cp{pair[0]}{pair[1]}",platforms=platforms))
    rank={}
    for i,t in enumerate(tags):
        rank.setdefault(t,i)
    candidates=[]
    for f in available_files(files,cutoff):
        if not f["filename"].endswith(".whl"):continue
        if f.get("requires_python") and ver not in SpecifierSet(f["requires_python"]):continue
        _,_,_,wheel_tags=parse_wheel_filename(f["filename"])
        match=wheel_tags.intersection(rank)
        if match:candidates.append((min(rank[t] for t in match),f["filename"],f))
    return [f for _,_,f in sorted(candidates,key=lambda x:x[:2])]

def build_candidate_rows(metadata, projects, pythons, cutoffs=None, platforms=PLATFORMS):
    """Choose the same release for all interpreters before checking wheels."""
    rows = []
    for day in (midpoint_cutoffs()[10:] if cutoffs is None else cutoffs):
        cutoff = cutoff_time(day)
        for project in projects:
            releases = metadata[project]
            version = select_version(releases, cutoff)
            for python in pythons:
                wheels = wheel_candidates(releases[version], cutoff, python, platforms) if version else []
                rows.append({
                    "package": project,
                    "cutoff_exclusive_utc": day,
                    "version": version,
                    "python": python,
                    "status": (
                        "wheel_candidate" if wheels else
                        "target_wheel_unavailable" if version else "not_released"
                    ),
                    "artifacts": [artifact(f, project, version) for f in wheels],
                })
    return rows


def candidate_environments(rows):
    """Deduplicate by interpreter, selected version and preferred wheel hash.

    A later-published preferred wheel can create a new candidate even when
    version stays the same. Availability gaps never become fake observations.
    """
    groups = {}
    for row in rows:
        if row["status"] != "wheel_candidate":
            continue
        preferred = row["artifacts"][0]
        key = (row["package"], row["version"], row["python"], preferred["sha256"])
        if key not in groups:
            groups[key] = {"package": key[0], "version": key[1], "python": key[2],
                           "preferred_artifact": preferred, "cutoffs": []}
        groups[key]["cutoffs"].append(row["cutoff_exclusive_utc"])
    return list(groups.values())


