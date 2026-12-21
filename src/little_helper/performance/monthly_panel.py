"""Metadata-only monthly release sampling; not a benchmark schedule or lock.

Freeze the calendar before looking at performance. Repeated release versions
remain in calendar rows but share an environment identity for measurement.
"""
from __future__ import annotations

import argparse
from calendar import monthrange
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .releases import (
    PROJECTS, REPOS, artifact, available_files, compatible_wheels, cutoff_time,
    csv_write, file_sha, first_upload, json_read, json_write, latest_at,
    tag_candidates, tag_map, version_key,
)

PYTHON = "3.11.16"
FIRST_YEAR = 2022
LAST_YEAR = 2026


def midpoint_cutoffs(first=FIRST_YEAR, last=LAST_YEAR):
    """Exact half of each UTC calendar month, exclusive publication cutoff."""
    return [(datetime(year,month,1,tzinfo=timezone.utc)+timedelta(days=monthrange(year,month)[1]/2)).isoformat()
            for year in range(first,last+1) for month in range(1,13)]


def eligible_wheels(files, cutoff):
    from packaging.specifiers import SpecifierSet
    from packaging.version import Version

    return [f for f in compatible_wheels(available_files(files, cutoff))
            if not f.get("requires_python") or Version(PYTHON) in SpecifierSet(f["requires_python"])]


def monthly_cells(packages, tags, cutoffs):
    rows = []
    for day in cutoffs:
        cutoff = cutoff_time(day)
        for project in PROJECTS:
            releases = packages[project]
            version = latest_at(project, releases, day)
            if version is None:
                rows.append({"package":project,"cutoff_exclusive_utc":day,"version":None,
                             "status":"not_released","wheel_candidates":[]})
                continue
            files = releases[version]
            wheels = eligible_wheels(files, cutoff)
            artifacts = [artifact(wheels[0],project,version)] if wheels else []
            runtime_needed = bool(project=="polars" and wheels and wheels[0]["filename"].endswith("-none-any.whl"))
            runtime_status = "not_applicable"
            if runtime_needed:
                # Current universal Polars package is a shim. Same-version
                # runtime candidate is necessary, but actual Requires-Dist
                # must be checked before considering this a complete lock.
                runtime = eligible_wheels(packages["polars-runtime-32"].get(version,[]),cutoff)
                runtime_status = "candidate_requires_metadata_verification" if runtime else "missing_candidate"
                if runtime:
                    artifacts.append(artifact(runtime[0],"polars-runtime-32",version))
            status = "wheel_candidate" if wheels and runtime_status!="missing_candidate" else (
                "runtime_wheel_unavailable" if wheels else "cp311_wheel_unavailable")
            source,engine = tag_candidates(project,version,tags)
            rows.append({"package":project,"cutoff_exclusive_utc":day,"version":version,
                         "status":status,"first_upload_utc":first_upload(files),
                         "first_surviving_nonyanked_upload_utc":first_upload(available_files(files,cutoff)),
                         "wheel_candidates":artifacts,"runtime_status":runtime_status,
                         "source_tags":source,"engine_tags":engine})
    return rows


def distinct_versions(rows):
    groups=defaultdict(list)
    for row in rows:
        if row["version"] is not None:
            groups[row["package"],row["version"]].append(row)
    result=[]
    for (p,v),group in sorted(groups.items(),key=lambda x:(x[0][0],version_key(x[0][1]))):
        eligible=[r for r in group if r["status"]=="wheel_candidate"]
        signatures={tuple(a["sha256"] for a in r["wheel_candidates"]) for r in eligible}
        result.append({"package":p,"version":v,
                       "selected_months":[r["cutoff_exclusive_utc"][:7] for r in group],
                       "candidate_months":[r["cutoff_exclusive_utc"][:7] for r in eligible],
                       "first_upload_utc":group[0]["first_upload_utc"],
                       "artifact_signatures":len(signatures),
                       "status":"wheel_candidate" if eligible else "unavailable_on_target",
                       "source_tags":group[0]["source_tags"],"engine_tags":group[0]["engine_tags"],
                       "wheel_candidates":eligible[0]["wheel_candidates"] if eligible else []})
    return result


def build_monthly_panel(metadata_dir,output_dir):
    src,out=Path(metadata_dir),Path(output_dir)
    filenames=[f"{p}.json" for p in (*PROJECTS,"polars-runtime-32")]
    tagfiles=[r.replace("/","_")+".tags" for r in REPOS]
    packages={p:json_read(src/f"{p}.json")["releases"] for p in (*PROJECTS,"polars-runtime-32")}
    tags={r:tag_map(src/(r.replace("/","_")+".tags")) for r in REPOS}
    cutoffs=midpoint_cutoffs()
    rows=monthly_cells(packages,tags,cutoffs)
    releases=distinct_versions(rows)
    counts={p:{"calendar_cells":sum(r["package"]==p for r in rows),
               "distinct_versions":sum(r["package"]==p for r in releases),
               "candidate_cells":sum(r["package"]==p and r["status"]=="wheel_candidate" for r in rows),
               "distinct_candidate_versions":sum(r["package"]==p and r["status"]=="wheel_candidate" for r in releases)}
            for p in PROJECTS}
    out.mkdir(parents=True,exist_ok=False)
    wide=[]
    for day in cutoffs:
        month={r["package"]:r for r in rows if r["cutoff_exclusive_utc"]==day}
        record={"cutoff_exclusive_utc":day}
        for p in PROJECTS:
            record[p]=month[p]["version"]
            record[f"{p}_status"]=month[p]["status"]
        wide.append(record)
    csv_write(out/"monthly_versions.csv",wide)
    csv_write(out/"unique_versions.csv",[
        {"package":r["package"],"version":r["version"],"status":r["status"],
         "first_upload_utc":r["first_upload_utc"],"selected_months":"|".join(r["selected_months"]),
         "candidate_months":"|".join(r["candidate_months"]),"artifact_signatures":r["artifact_signatures"],
         "source_tags":"|".join(f"{t['repo']}@{t['tag']}:{t['commit_candidate']}" for t in r["source_tags"])}
        for r in releases])
    json_write(out/"monthly_release_panel.json",{
        "schema_version":1,"kind":"dataframe_monthly_release_inventory","status":"metadata_only_not_authorized",
        "calendar_rule":"Exact halfway point of each UTC calendar month, exclusive, Jan 2022 through Dec 2026",
        "selection_rule":"Highest stable final/post release with surviving non-yanked file before cutoff; no fallback if wheel unavailable",
        "qualification_note":"Surviving files and yanking state at snapshot; wheel tag and Requires-Python screen only. Full dependency METADATA, ABI/API checks, artifact acquisition and actual imports pending.",
        "target_python":PYTHON,"target_platform":"Linux glibc x86-64",
        "counts":counts,"cutoffs":cutoffs,"rows":rows,"unique_releases":releases,
        "sources":[{"filename":name,"sha256":file_sha(src/name),"bytes":(src/name).stat().st_size,
                    "snapshot_file_mtime_utc":datetime.fromtimestamp((src/name).stat().st_mtime,timezone.utc).isoformat(),
                    "source":f"https://pypi.org/pypi/{name[:-5]}/json" if name in filenames else
                    f"git ls-remote --tags https://github.com/{REPOS[tagfiles.index(name)]}.git"}
                   for name in filenames+tagfiles]})
    return counts


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--metadata-dir",required=True)
    p.add_argument("--output",required=True)
    a=p.parse_args()
    print(build_monthly_panel(a.metadata_dir,a.output))


if __name__=="__main__":
    main()
