"""Aggregate Git contributor identity sensitivity, retention, and first-patch paths."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import json
from pathlib import Path
import re
import subprocess
import tempfile

import polars as pl

from aggregate import Census, PR_START, assistance_tool, month, write_atomic
from git_measurements import assisted_trailers, submodule_only_ids
from little_helper import config, freeze

DETAIL = {"linux", "llvm", "mesa", "gcc", "ffmpeg", "glibc", "postgresql", "numpy"}
START = date(2015, 1, 1)
ROLLUP_START = date(2019, 1, 1)
ADDR = re.compile(r"(.*?)\s*<([^<>]+)>")
VALID_NAME = re.compile(r"[^<>\r\n\x00]+")


def aliases(pairs, mailmap=None):
    """Group exact normalized emails and name aliases within a single project."""
    parent = list(range(len(pairs)))

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    mapped = {}
    if mailmap:
        valid = [(n, e) for n,e in pairs if VALID_NAME.fullmatch(n or " ") and VALID_NAME.fullmatch(e)]
        request = "".join(f"{n or ''} <{e}>\n" for n,e in valid)
        result = subprocess.run(["git","-c",f"mailmap.file={mailmap.resolve()}","check-mailmap","--stdin"],
                                input=request,capture_output=True,text=True,check=True)
        for pair, line in zip(valid,result.stdout.splitlines(),strict=True):
            match = ADDR.fullmatch(line)
            if match:
                mapped[pair] = match.groups()
    index = {}
    for i,(name,email) in enumerate(pairs):
        canonical_name, canonical_email = mapped.get((name,email),(name,email))
        for key in [("email",email),("email",canonical_email),("name",name),("name",canonical_name)]:
            kind,value = key
            value = " ".join((value or "").casefold().split())
            if not value or (kind == "name" and not mailmap and len(value.split()) < 2):
                continue
            previous = index.setdefault((kind,value), i)
            parent[root(i)] = root(previous)
    return [root(i) for i in range(len(pairs))]


def cohort_frame(commits, until, mailmap, windows=(30,60)):
    pairs = commits.select("author_name","email").unique(maintain_order=True)
    identity = pairs.with_columns(pl.Series("person",aliases(pairs.rows(),mailmap),dtype=pl.Int64))
    rows = (commits.join(identity,on=["author_name","email"],nulls_equal=True,how="left")
            .with_columns(pl.col("clock").dt.date().alias("day")))
    people = rows.group_by("person").agg(pl.col("day").min().alias("entry"))
    # Stacked commits on the first day don't count as a return visit.
    rows = rows.join(people,on="person").with_columns(
        pl.when(pl.col("day")==pl.col("entry")).then(pl.lit("entry day")).otherwise(pl.lit("later day")).alias("tenure"),
    )
    lag = (pl.col("day")-pl.col("entry")).dt.total_days()
    later_activity = [lag.is_between(61,90).any().alias("returned_days_61_90")] if 90 in windows else []
    returned = rows.filter(pl.col("day")>pl.col("entry")).group_by("person").agg(
        lag.min().alias("lag"), *later_activity,
    )
    late_return = [
        ((pl.col("entry")+pl.duration(days=90)<until)&pl.col("returned_days_61_90"))
        .sum().alias("return_days_61_90")
    ] if 90 in windows else []
    entry = (people.join(returned,on="person",how="left").with_columns(pl.col("entry").dt.truncate("1mo").alias("month"))
             .group_by("month").agg(
                 pl.len().alias("new_alias"),
                 *[(pl.col("entry")+pl.duration(days=k)<until).sum().alias(f"eligible_{k}d") for k in windows],
                 *[((pl.col("entry")+pl.duration(days=k)<until)&(pl.col("lag")<=k)).sum()
                   .alias(f"return_{k}d") for k in windows],
                 *late_return,
             ))
    email = (commits.group_by("email").agg(pl.col("clock").min().alias("first"))
             .with_columns(month("first").alias("month")).group_by("month").len(name="new_email"))
    contributors = (rows.select("person","month","entry").unique().group_by("month")
                    .agg((pl.col("entry").dt.truncate("1mo")<pl.col("month")).sum().alias("established_alias"),
                         pl.len().alias("all_alias")))
    count = rows.group_by("month").agg(
        pl.len().alias("commits_with_identity"),
        (pl.col("entry").dt.truncate("1mo")==pl.col("month")).sum().alias("newcomer_commits"),
    )
    monthly = (count.join(entry,on="month",how="left").join(email,on="month",how="left")
               .join(contributors,on="month",how="left").fill_null(0).sort("month")).filter(pl.col("month")>=START)
    return monthly,rows


def path_profile(census,pid,rows,tmp,at):
    first = (rows.sort("clock","sha").unique("person",keep="first",maintain_order=True)
             .filter(pl.col("month")>=ROLLUP_START).select("sha","month").with_columns(pl.lit("First commit").alias("tenure")))
    later = (rows.filter(pl.col("month")>=ROLLUP_START,pl.col("entry").dt.truncate("1mo")<pl.col("month"))
             .select("sha","month").with_columns(pl.lit("Established").alias("tenure")))
    population = pl.concat([first,later])
    files = census.read(pid,"commit_files",["sha","path","added","deleted","is_docs","is_test","is_ci","is_build",
                                           "is_vendored","is_generated"],tmp)
    def read(table, columns, predicate=None):
        return census.read(pid,table,columns,tmp,predicate)

    trailers = assisted_trailers(read,PR_START,at)
    ai = (trailers.filter(pl.col("value").map_elements(lambda x: bool(assistance_tool(x)),return_dtype=pl.Boolean))
          ["sha"].unique().to_list()) if trailers.height else []
    marked = population.with_columns(pl.col("sha").is_in(ai).alias("ai_naming_assisted_by"))
    summary = marked.group_by("month","tenure").agg(pl.len().alias("commits"),pl.col("ai_naming_assisted_by").sum())
    if files.is_empty():
        return summary,[]
    paths = (files.join(population,on="sha",how="inner").unique(["sha","path"])
             .filter(~pl.any_horizontal("is_vendored","is_generated").fill_null(False))
             .with_columns(
                 pl.when(pl.col("path").str.contains("/")).then(pl.col("path").str.split("/").list.first())
                 .otherwise(pl.lit("(root)")).alias("top_directory"),
                 (pl.col("added").fill_null(0)+pl.col("deleted").fill_null(0)).alias("churn"),
             ))
    profile = paths.group_by("month","tenure","top_directory").agg(
        pl.col("sha").n_unique().alias("commits_touching_directory"), pl.len().alias("file_changes"),
        pl.col("churn").sum().alias("lines_changed"), pl.col("is_docs").sum().alias("docs_files"),
        pl.col("is_test").sum().alias("test_files"),
    )
    per_commit = paths.group_by("sha","month","tenure").agg(pl.len().alias("files"),pl.col("churn").sum())
    summary = summary.join(per_commit.group_by("month","tenure").agg(
        pl.col("files").median().alias("median_files"),pl.col("churn").median().alias("median_lines_changed"),
        pl.col("files").sum().alias("file_changes"),pl.col("churn").sum().alias("lines_changed"),
    ),on=["month","tenure"],how="left")
    return summary,profile.to_dicts()


def analyze(census,pid,at,mailmap,windows=(30,60),include_paths=True):
    with tempfile.TemporaryDirectory(prefix="lh-git-cohort-") as d:
        tmp=Path(d)

        def read(table, columns, predicate=None):
            return census.read(pid,table,columns,tmp,predicate)

        commits=census.read(pid,"commits",["sha","author_name","author_email","author_time","committer_time",
                    "on_default","is_merge","author_is_bot"],tmp)
        if commits.is_empty():
            raise ValueError("missing commit partition")
        commits=(commits.with_columns(pl.coalesce("committer_time","author_time").alias("clock"),
                    pl.col("author_email").str.strip_chars().str.to_lowercase().alias("email"))
                 .filter("on_default",~pl.col("is_merge"),~pl.col("author_is_bot"),pl.col("clock")<at,
                         pl.col("clock").dt.year()>=1980,pl.col("email").str.len_bytes()>0)
                 .select("sha","author_name","email","clock").sort("clock").unique("sha",keep="first")
                 .with_columns(month("clock").alias("month")))
        if pid=="boost":
            commits=commits.join(submodule_only_ids(read,pid),on="sha",how="anti")
        monthly,dated=cohort_frame(commits,at.date(),mailmap if pid=="linux" else None,windows)
        if include_paths and pid in DETAIL:
            first,paths=path_profile(census,pid,dated,tmp,at)
            first=first.to_dicts()
        else:
            first,paths=[],[]
    return {"git_contributor_month":monthly.to_dicts(),"patch_tenure_month":first,"patch_directory_month":paths}


def publish(scratch,ids):
    frames={}
    for pid in ids:
        for key,records in json.loads((scratch/"git-checkpoints"/f"{pid}.json").read_text()).items():
            frames.setdefault(key,[]).extend({"project":pid,**row} for row in records)
    for key,rows in frames.items():
        if rows:
            frame=(pl.DataFrame(rows,infer_schema_length=None).with_columns(pl.col("month").str.to_date())
                   .sort("project","month"))
            write_atomic(frame,scratch/f"{key}.parquet")
            print(f"{key}: {len(rows):,} aggregate rows",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scratch",type=Path)
    parser.add_argument("--linux-mailmap",type=Path,required=True)
    parser.add_argument("--workers",type=int,default=9)
    parser.add_argument("--projects",nargs="+")
    args=parser.parse_args()
    scratch=args.scratch
    checkpoints=scratch/"git-checkpoints"
    checkpoints.mkdir(parents=True,exist_ok=True)
    at=freeze.study_freeze().at
    ids=args.projects or config.set_members("census")
    todo=[p for p in ids if not (checkpoints/f"{p}.json").exists()]
    if not todo:
        publish(scratch,ids)
        return
    census=Census(args.workers,("commits","commit_files","trailers","trees"))

    def process(pid):
        result=analyze(census,pid,at,args.linux_mailmap)
        path=checkpoints/f"{pid}.json"
        tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result,default=str,separators=(",",":")))
        tmp.replace(path)

    failed=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures={pool.submit(process,p):p for p in todo}
        for i,future in enumerate(as_completed(futures),1):
            try:
                future.result()
            except Exception as exc:
                failed.append(futures[future])
                print(f"Failed {futures[future]}: {type(exc).__name__}: {str(exc).splitlines()[0][:115] if isinstance(exc,pl.exceptions.PolarsError) else ''}",flush=True)
            if i%50==0 or i==len(todo):
                print(f"Git {i:,}/{len(todo):,} processed ({len(failed)} failures)",flush=True)
    if failed:
        raise SystemExit(f"{len(failed)} failures; rerun to retry")
    publish(scratch,ids)


if __name__=="__main__":
    main()
