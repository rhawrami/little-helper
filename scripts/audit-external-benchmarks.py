#!/usr/bin/env python3
"""Inventory the frozen external results without executing upstream code."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import itertools
import json
import math
from pathlib import Path
import re
import statistics
import tarfile

import polars as pl

ROOT = Path(__file__).resolve().parents[1]


def unpack(archive, predicate):
    # No extractall: consume only selected files, never execute upstream scripts.
    with tarfile.open(archive) as tar:
        for member in tar:
            path = member.name.partition("/")[2]
            if member.isfile() and predicate(path):
                yield path, tar.extractfile(member).read()


def date_ms(x):
    return datetime.fromtimestamp(x / 1000, timezone.utc).isoformat() if x else None


def bounds(values):
    vals = sorted({str(v) for v in values if v is not None and v != ""})
    return {"first": vals[0] if vals else None, "last": vals[-1] if vals else None,
            "distinct": len(vals), "months": sorted({v[:7] for v in vals})}


def valid(v):
    return isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


def write_rows(out, name, rows):
    if rows:
        pl.DataFrame(rows, infer_schema_length=None).write_parquet(out / (name + ".parquet"))


def clickbench(raw, out):
    runs, trials, queries = [], [], []
    pat = re.compile(r"^(versions|(?:duckdb|pandas|polars)[^/]*)/results/.*\.json$")
    archive = next((raw / "clickbench").glob("*.tar.gz"))
    for path, data in unpack(archive, lambda x: pat.match(x) or x == "versions/data.generated.js"):
        if path.endswith(".js"):
            # Query ordering is from the published dataset array, not alphabetical filenames.
            s = data.decode().split("const datasets = ",1)[1]
            ds, _ = json.JSONDecoder().raw_decode(s)
            for dataset in ds:
                for query in dataset["queries"]:
                    queries.append({"query_index":len(queries), "dataset":dataset["name"], "query":query})
            continue
        j = json.loads(data)
        variant = path.split("/")[0]
        versioned = variant == "versions"
        result = j.get("result", [])
        date_path = re.search(r"/(\d{8})/", path)
        archive_date = datetime.strptime(date_path[1], "%Y%m%d").date().isoformat() if date_path else None
        date = j.get("date")
        run = {"path":path, "project":"clickhouse" if versioned else variant.split("-")[0],
               "variant":variant, "machine":j.get("machine"), "measurement_date":date,
               "archive_date":archive_date, "date_disagreement": bool(date and archive_date and date != archive_date),
               "release_date":j.get("release_date"), "software_version":j.get("actual_version") or j.get("version"),
               "reported_version":j.get("version"), "cluster_size":j.get("cluster_size"),
               "tags":json.dumps(j.get("tags", [])), "tuned":j.get("tuned"),
               "protocol_era": "versions" if versioned else ("startup-inclusive" if (archive_date or date or "") >= "2026-12-13" else "pre-startup-change"),
               "query_slots":len(result), "status":"result" if result else "missing_or_error",
               "load_time_json":json.dumps(j.get("load_time")), "data_size_json":json.dumps(j.get("data_size")),
               "startup_time":j.get("startup_time"),
               "valid_queries":sum(any(valid(v) for v in q) for q in result if isinstance(q,list))}
        runs.append(run)
        for n, q in enumerate(result):
            if not isinstance(q,list):q=[q]
            for i,v in enumerate(q):
                no_cold = "no-cold" in j.get("tags",[])
                trials.append({"path":path,"query_index":n,"repetition":i,
                    "cache_arm":"hot" if i or no_cold else "first", "seconds":float(v) if valid(v) else None,
                    "status":"ok" if valid(v) else "invalid_or_missing", "raw_value":json.dumps(v)})
    write_rows(out,"clickbench_runs",runs);write_rows(out,"clickbench_trials",trials);write_rows(out,"clickhouse_query_definitions",queries)
    assert len(queries)==349
    grouped=defaultdict(list)
    for r in runs:grouped[(r["variant"],r["machine"])].append(r)
    coverage=[]
    for (variant,machine), rr in sorted(grouped.items(),key=lambda x:str(x[0])):
        b=bounds(r["release_date"] if variant=="versions" else r["measurement_date"] for r in rr)
        coverage.append({"variant":variant,"machine":machine,"files":len(rr),
                         "explicit_version":sum(bool(r["software_version"]) for r in rr),
                         "full_query_files":sum(r["valid_queries"]==r["query_slots"] and r["query_slots"]>0 for r in rr),
                         "date_disagreements":sum(r["date_disagreement"] for r in rr), **b})
    write_rows(out,"clickbench_coverage",coverage)
    # Fixed common hot-query basket for releases on the reported common machine,
    # exploratory only: not proof of identical settings or datasets.
    ver = [r for r in runs if r["variant"]=="versions"]
    selected=sorted([r for r in ver if r["reported_version"] != "master" and r["release_date"] and "2022-11-01"<=r["release_date"]<="2026-12-21"], key=lambda r:(r["release_date"],r["path"]))
    groups=defaultdict(list)
    paths={r["path"] for r in selected}
    for t in trials:
        if t["path"] in paths and t["cache_arm"]=="hot" and t["status"]=="ok":
            groups[(t["path"],t["query_index"])].append(t["seconds"])
    common=set.intersection(*(set(n for (path,n), values in groups.items() if path==r["path"] and len(values)>=5) for r in selected)) if selected else set()
    # Same reported machine and five eligible hot repeats across all selected releases.
    # This is still a candidate basket: query/protocol semantics must be independently checked.
    baseline=selected[0] if selected else None
    panel=[]
    if baseline and common:
        for r in selected:
            ratios=[statistics.median(groups[(baseline["path"],n)])/statistics.median(groups[(r["path"],n)]) for n in common]
            panel.append({"path":r["path"], "release_date":r["release_date"],"software_version":r["software_version"],
                          "machine":r["machine"],"queries":len(common),"baseline_version":baseline["software_version"],
                          "geomean_hot_speedup":math.exp(statistics.mean(map(math.log,ratios)))})
    write_rows(out,"clickhouse_candidate_hot_panel",panel)
    # Exact same-date, same-machine dataframe slots only, no version inference.
    matched=[]
    frame_variants={"pandas","polars-dataframe","duckdb-dataframe"}
    by_date=defaultdict(list)
    for r in runs:
        if r["variant"] in frame_variants and r["measurement_date"] and r["machine"]:
            by_date[(r["measurement_date"],r["machine"])].append(r["variant"])
    for (d,m), variants in sorted(by_date.items()):
        if frame_variants.issubset(variants):
            matched.append({"date":d,"machine":m,"variants":sorted(set(variants))})
    return {"cross_engine_runs":len(runs)-len(ver),"version_runs":len(ver),
            "cross_engine_explicit_version":sum(bool(r["software_version"]) for r in runs if r["variant"]!="versions"),
            "cross_engine_by_variant":dict(Counter(r["variant"] for r in runs if r["variant"]!="versions")),
            "versions_release_dates":bounds(r["release_date"] for r in ver),
            "versions_in_window":len(selected),"common_hot_queries_in_window":len(common),
            "common_hot_query_indices":sorted(common),"candidate_panel_first":panel[0] if panel else None, "candidate_panel_last":panel[-1] if panel else None,"matched_dataframe_dates":matched,"coverage":coverage}


def sklearn(raw,out):
    runs, benches=[],[]
    archive=next((raw/"scikit-learn").glob("*.tar.gz"))
    for path,data in unpack(archive,lambda p:p.startswith("results/") and p.endswith(".json")):
        j=json.loads(data)
        if "commit_hash" not in j or not isinstance(j.get("results"),dict):continue
        started=[]
        cols=j.get("result_columns",[])
        for name,result in j["results"].items():
            if not isinstance(result,list):continue
            d=dict(zip(cols,result))
            vals=d.get("result")
            if not isinstance(vals,list):vals=[vals]
            axes=d.get("params") or []
            combos=list(itertools.product(*axes)) if axes else [()]
            if d.get("started_at"):started.append(d["started_at"])
            for i,v in enumerate(vals):
                benches.append({"path":path,"name":name,"combo":i,
                    "params_json":json.dumps(combos[i]) if i<len(combos) else None,
                    "benchmark_version":d.get("version"),"value":float(v) if isinstance(v,(int,float)) and math.isfinite(v) else None,
                    "raw_value":json.dumps(v),"started_at":date_ms(d.get("started_at")),
                    "metric":"seconds" if name.split(".")[-1].startswith("time_") else ("bytes" if name.split(".")[-1].startswith(("peakmem","mem_")) else "unknown")})
        runs.append({"path":path,"commit_hash":j["commit_hash"],"commit_date":date_ms(j.get("date")),
                     "started_at":date_ms(min(started)) if started else None,"env_name":j.get("env_name"),
                     "python":j.get("python"),"params_json":json.dumps(j.get("params"),sort_keys=True),
                     "requirements_json":json.dumps(j.get("requirements"),sort_keys=True),
                     "benchmark_count":len(j["results"])})
    write_rows(out,"sklearn_runs",runs);write_rows(out,"sklearn_values",benches)
    return {"runs":len(runs),"values":len(benches),"unique_commits":len({r["commit_hash"] for r in runs}),
            "commit_dates":bounds(r["commit_date"] for r in runs),"measurement_start_dates":bounds(r["started_at"] for r in runs),
            "python_counts":dict(Counter(r["python"] for r in runs)),"benchmark_names":len({b["name"] for b in benches})}


def pandas(raw,out):
    root=raw/"pandas"
    v2=next(root.glob("8*/data"))
    runs=pl.read_parquet(v2/"runs.parquet")
    bench_files=sorted(v2.glob("benchmarks/week=*/data.parquet"))
    value_files=sorted(v2.glob("values/week=*/data.parquet"))
    both={p.parent.name for p in bench_files}&{p.parent.name for p in value_files}
    counts=[]
    for p in bench_files+value_files:
        f=pl.scan_parquet(p)
        counts.append({"table":p.parent.parent.name,"week":p.parent.name,"rows":f.select(pl.len()).collect().item(),
                       "commits":f.select(pl.col("sha").n_unique()).collect().item()})
    write_rows(out,"pandas_partition_coverage",counts)
    started = []
    for p in bench_files:
        b=pl.scan_parquet(p).select(pl.col("started_at").min().alias("min"),pl.col("started_at").max().alias("max")).collect().to_dicts()[0]
        started.extend(date_ms(x) for x in b.values() if x)
    outj={"runs":runs.height,"commit_dates":bounds(runs["date"].to_list()),"measurement_start_bounds":{"first":min(started) if started else None,"last":max(started) if started else None},
          "benchmark_partitions":len(bench_files),"value_partitions":len(value_files),"paired_partitions":len(both),
          "benchmark_rows":sum(x["rows"] for x in counts if x["table"]=="benchmarks"),
          "value_rows":sum(x["rows"] for x in counts if x["table"]=="values")}
    legacy=next(root.glob("711*/data/results-lfs.parquet"),None)
    if legacy:
        lf=pl.scan_parquet(legacy)
        agg=lf.select(pl.len().alias("rows"),pl.col("sha").n_unique().alias("commits"),
            pl.col("name").n_unique().alias("benchmarks"),pl.col("date").min().alias("first"),
            pl.col("date").max().alias("last")).collect().to_dicts()[0]
        by_month=lf.group_by(pl.col("date").dt.strftime("%Y-%m").alias("month")).agg(
            pl.len().alias("rows"),pl.col("sha").n_unique().alias("commits")).sort("month").collect()
        by_month.write_parquet(out/"pandas_legacy_months.parquet")
        outj["legacy"]={**agg,"months":by_month["month"].to_list()}
    return outj


def duckdb(raw,out):
    traces=[]
    for f in sorted((raw/"duckdb-retrospective").glob("*.json")):
        j=json.loads(f.read_text())
        for i,t in enumerate(j["data"]):
            for k,(x,y) in enumerate(zip(t.get("x",[]),t.get("y",[]))):
                traces.append({"file":f.name,"trace":i,"name":t.get("name"),"position":k,
                               "x":str(x),"y":float(y) if isinstance(y,(int,float)) else None,
                               "trace_metadata":json.dumps({key:t.get(key) for key in ["legendgroup","xaxis","yaxis","hovertemplate","customdata"] if key in t}) if k==0 else None})
    write_rows(out,"duckdb_retrospective_chart_points",traces)
    result={"chart_files":len({x["file"] for x in traces}),"chart_points":len(traces)}
    for f in (raw/"duckdb-dashboard").rglob("*.parquet"):
        q=pl.scan_parquet(f)
        sch=q.collect_schema()
        info={"rows":q.select(pl.len()).collect().item(),"columns":list(sch)}
        for c in ["merge_commit_date","run_timestamp","duckdb_version"]:
            if c in sch:
                if c=="duckdb_version":info[c+"_distinct"]=q.select(pl.col(c).n_unique()).collect().item()
                else:info[c]=q.select(pl.col(c).min().alias("first"),pl.col(c).max().alias("last")).collect().to_dicts()[0]
        result[f.stem]=info
    return result


def h2o(raw,out):
    file=next((raw/"h2o").glob("*.tar.gz"))
    import io
    _,data=next(unpack(file,lambda p:p=="time.csv"))
    df=pl.read_csv(io.BytesIO(data),infer_schema_length=0)
    subset=df.filter(pl.col("solution").str.to_lowercase().str.contains("duckdb|polars|pandas")).with_columns(
        pl.from_epoch(pl.col("timestamp").cast(pl.Float64,strict=False).cast(pl.Int64),time_unit="s").alias("measured_at"))
    subset.write_parquet(out/"h2o_selected_results.parquet")
    grouped=subset.group_by("solution","machine_type").agg(pl.len().alias("rows"),
        pl.col("version").n_unique().alias("versions"), pl.col("measured_at").min().alias("first"),
        pl.col("measured_at").max().alias("last")).sort("solution","machine_type")
    grouped.write_parquet(out/"h2o_coverage.parquet")
    return {"all_rows":df.height,"selected_rows":subset.height,"coverage":grouped.to_dicts()}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw",type=Path,default=ROOT/"data/raw/external-benchmarks")
    ap.add_argument("--out",type=Path,default=ROOT/"data/derived/external-benchmarks")
    args=ap.parse_args();args.out.mkdir(parents=True,exist_ok=True)
    report={}
    for name,func in [("clickbench",clickbench),("scikit_learn",sklearn),("pandas",pandas),("duckdb",duckdb),("h2o",h2o)]:
        print("Auditing",name,flush=True)
        report[name]=func(args.raw,args.out)
    (args.out/"coverage.json").write_text(json.dumps(report,indent=2,default=str)+"\n")


if __name__=="__main__":
    main()
