"""Locate reviewed policy edits on the captured default branch."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from pathlib import Path
import tempfile

import polars as pl

from aggregate import Census, write_atomic
from little_helper import freeze


def land_history(frame, targets):
    parents = dict(frame.select("sha","parents").iter_rows())
    first = {sha:t for sha,t in frame.filter("first_parent").select("sha","clock").iter_rows()}
    predecessors = {parents[sha][0] for sha in first if parents[sha]}
    tips = set(first) - predecessors
    if len(tips) != 1:
        raise ValueError("cannot isolate one default branch")
    mainline = []
    tip = tips.pop()
    while tip in first:
        mainline.append(tip)
        tip = parents[tip][0] if parents[tip] else None
    seen, found = set(), {}
    for anchor in reversed(mainline):
        frontier = [anchor]
        while frontier:
            sha = frontier.pop()
            if sha in seen:
                continue
            seen.add(sha)
            if sha in targets:
                found[sha] = anchor, first[anchor]
            frontier.extend(parents.get(sha, ()))
        if len(found) == len(targets):
            break
    return found


def audit(census,pid,rows):
    with tempfile.TemporaryDirectory(prefix="lh-policy-history-") as temp:
        frame = census.read(pid,"commits",["sha","parents","repo","on_default","first_parent","author_time","committer_time"],
                            Path(temp),pl.col("on_default"))
    frame = frame.with_columns(pl.coalesce("committer_time","author_time").alias("clock"))
    remaining = []
    for repo in {row["repo"] for row in rows}:
        group = [row for row in rows if row["repo"]==repo]
        nodes=frame.filter(pl.col("repo")==repo)
        dated=land_history(nodes,{row["sha"] for row in group})
        for row in group:
            if row["sha"] not in dated:
                raise ValueError(f"unresolved event {row['event']}")
            merge,when = dated[row["sha"]]
            remaining.append({**row,"landed_sha":merge,"date":when.date(),
                              "source":f"https://{repo}/commit/{row['sha']}"})
    return remaining


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch",type=Path)
    args=parser.parse_args()
    by=defaultdict(list)
    with Path(__file__).with_name("policy_events.csv").open() as source:
        for row in csv.DictReader(source):
            by[row["project"]].append(row)
    c=Census(5,("commits",))
    records=[]
    with ThreadPoolExecutor(max_workers=5) as pool:
        for rows in pool.map(lambda item:audit(c,*item),by.items()):
            records.extend(rows)
    cutoff=freeze.study_freeze().at.date()
    if any(row["date"]>=cutoff for row in records):
        raise ValueError("reviewed policy change landed after the study freeze")
    result=pl.DataFrame(records,infer_schema_length=None).sort("date","project")
    write_atomic(result,args.scratch/"policy_events.parquet")
    for row in result.select("event","date").iter_rows():
        print(*row)


if __name__=="__main__":
    main()
