#!/usr/bin/env python3
"""Offline temporal measures; separate controlled and observational evidence."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date
import importlib.util
import itertools
import json
import math
from pathlib import Path
import statistics

import polars as pl

ROOT = Path(__file__).resolve().parents[1]
KEY = ["name", "version", "parameters"]
THRESHOLDS = (1.1, 1.2, 1.3)


def geo(xs):
    return math.exp(statistics.mean(map(math.log, xs)))


def direction(speedup, threshold):
    if speedup >= threshold:
        return 1
    if speedup <= 1 / threshold:
        return -1
    return 0


def write(out, name, rows):
    d = rows if isinstance(rows, pl.DataFrame) else pl.DataFrame(rows)
    d.write_parquet(out / f"{name}.parquet")
    return d


def local_campaign(root, out):
    # Revalidate raw observation provenance instead of trusting derived CSVs.
    spec = importlib.util.spec_from_file_location("monthly", ROOT / "scripts/analyze-dataframe-monthly.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    meta, tables = mod.analyze(root)
    transitions = tables["adjacent_effects"]
    groups = defaultdict(list)
    for t in transitions:
        groups[t["project"], t["month"][:4]].append(t)
    rates = []
    for (project, year), rows in sorted(groups.items()):
        for threshold in THRESHOLDS:
            n = len(rows)
            counts = {}
            for label, sign in [("improvement", 1), ("regression", -1)]:
                counts[label] = sum(direction(r["speedup"], threshold) == sign for r in rows)
                counts[label + "_ci"] = sum(direction(r["ci95_low" if sign == 1 else "ci95_high"], threshold) == sign for r in rows)
                counts[label + "_cpu_agrees"] = sum(direction(r["speedup"], threshold) == direction(r["cpu_speedup"], threshold) == sign for r in rows)
            rates.append(dict(project=project, year=int(year), threshold=threshold,
                              release_transitions=len({r["month"] for r in rows}), case_transitions=n,
                              **counts, net_log_speedup=sum(math.log(r["speedup"]) for r in rows)/len(mod.CASES)))
    write(out, "local_transition_rates", rates)
    controls = []
    for t in THRESHOLDS:
        rs = meta["aa_controls"]
        controls.append(dict(threshold=t, anchors=len(rs), point_exceeds=sum(direction(r["speedup"],t)!=0 for r in rs),
                             interval_exceeds=sum(r["ci95_low"]>=t or r["ci95_high"]<=1/t for r in rs)))
    write(out, "local_aa_thresholds", controls)
    # Same fixture, tasks and months; ratios of case medians, no pooled timed phases.
    panel = defaultdict(dict)
    for r in tables["monthly_panel"]:
        panel[r["month"],r["case"]][r["project"]] = r["median_wall_ms"]
    convergence = []
    for month in sorted({m for m,c in panel}):
        for a,b in itertools.combinations(sorted(mod.PROJECTS),2):
            ratios = [panel[month,c][a]/panel[month,c][b] for c in mod.CASES]
            for scope, vals in [("all", ratios), *zip(mod.CASES, ([x] for x in ratios))]:
                convergence.append(dict(month=month,project_a=a,project_b=b,scope=scope,
                                        a_over_b=geo(vals),absolute_gap=geo([max(x,1/x) for x in vals])))
    write(out,"local_convergence",convergence)
    write(out,"local_period_index",tables["period_index"])
    write(out,"local_monthly_panel",tables["monthly_panel"])
    write(out,"local_adjacent_effects",transitions)
    return meta["raw_runs_sha256"], rates, controls, convergence


def clickhouse(data,out):
    d = pl.read_parquet(data/"clickhouse_qualified_candidate_panel.parquet")
    versions = sorted(d.select("version","release_date").unique().iter_rows(), key=lambda x:(x[1],tuple(map(int,x[0].split(".")))))
    # Latest sampled semantic version as of each date, no backwards motion
    # when a patch for an old branch appears later.
    selected = []
    for v, day in versions:
        if not selected or tuple(map(int,v.split("."))) > tuple(map(int,selected[-1][0].split("."))):
            selected.append((v,day))
    write(out,"clickhouse_monotone_releases",[dict(version=v,release_date=day) for v,day in selected])
    ends = [[x for x in selected if x[1] <= f"{y}-12-21"][-1] for y in range(2022,2027)]
    rows = []
    for a,b in zip(ends,ends[1:]):
        days = (date.fromisoformat(b[1])-date.fromisoformat(a[1])).days
        if days <= 0:
            continue
        for arm,scope in d.select("arm","scope").unique().sort("arm","scope").iter_rows():
            sub=d.filter((pl.col("arm")==arm)&(pl.col("scope")==scope))
            change=sub.filter(pl.col("version")==b[0])["speedup"].item()/sub.filter(pl.col("version")==a[0])["speedup"].item()
            rows.append(dict(arm=arm,scope=scope,start_version=a[0],end_version=b[0],start=a[1],end=b[1],days=days,
                             speedup=change,annualized_speedup=change**(365.2425/days)))
    write(out,"clickhouse_period_rates",rows)
    q = pl.read_parquet(data/"clickhouse_qualified_query_ratios.parquet")
    all_rows = []
    for a,b in zip(selected, selected[1:]):
        pair=q.filter(pl.col("version")==a[0]).join(q.filter(pl.col("version")==b[0]),on=["arm","query_index","dataset"],validate="1:1",suffix="_new")
        for arm,groups in pair.group_by("arm"):
            vals=(groups["seconds"]/groups["seconds_new"]).to_list()
            for t in THRESHOLDS:
                all_rows.append(dict(year=int(b[1][:4]),arm=arm[0],older=a[0],newer=b[0],date=b[1],threshold=t,
                                     queries=len(vals),improvements=sum(direction(x,t)==1 for x in vals),
                                     regressions=sum(direction(x,t)==-1 for x in vals)))
    write(out,"clickhouse_transition_rates",all_rows)
    return len(versions),len(selected),rows


def window_stats(v):
    """Require contiguous case coverage in a fixed stratum, split by calendar year."""
    v=v.sort("case_id","j")
    expr=[]
    for l,shift in [("pre",1),("post",-4),("persist",-9)]:
        for stat in ("median","min","max"):
            expr.append(getattr(pl.col("result").shift(shift),f"rolling_{stat}")(5).over("case_id").alias(f"{l}_{stat}"))
    v=v.with_columns(expr).filter(pl.col("pre_median").is_not_null()&pl.col("persist_median").is_not_null())
    return v.with_columns(
        pl.all_horizontal(*[pl.col(f"{l}_max")/pl.col(f"{l}_min")<=1.25 for l in ("pre","post","persist")]).alias("stable"),
        (pl.col("pre_median")/pl.col("post_median")).alias("ratio"),
        (pl.col("pre_median")/pl.col("persist_median")).alias("persist_ratio"))


def pandas_windows(data,out,raw):
    pieces=[]; event_rows=[]; coverage=[]
    # Disjoint calendar years avoid duplicate 60-commit overlap. Do not splice timings.
    for year,source in [(2025,data/"pandas-legacy"),(2026,data)]:
        env=pl.read_parquet(source/"pandas_environments.parquet").filter(pl.col("date").dt.year()==year)
        cases=pl.read_parquet(source/"pandas_case_definitions.parquet").filter("definition_verified")
        for (stratum,), ix in env.group_by("stratum"):
            n=ix.height
            if n<20: continue
            ix=ix.sort("date","sha").with_row_index("j")
            d=pl.read_parquet(str(source/"pandas_case_values"/stratum.replace(":","_")/"*.parquet")).join(ix.select("i","j"),on="i",validate="m:1").join(cases,on="case_id",validate="m:1")
            assert d.select(pl.struct("i","case_id").n_unique()).item()==d.height
            fixed=d.group_by("case_id").len().filter(pl.col("len")==n).select("case_id")
            if not fixed.height: continue
            v=window_stats(d.join(fixed,on="case_id",validate="m:1").select("case_id","j","result"))
            assert v.height==fixed.height*(n-14)
            coverage.append(dict(year=year,stratum=stratum,commits=n,first=ix["date"].min().isoformat(),last=ix["date"].max().isoformat(),cases=fixed.height,windows=v.height))
            for t in (1.2,1.3,1.5):
                flags=v.with_columns(pl.when(pl.col("stable") & (pl.col("ratio")>=t) & (pl.col("persist_ratio")>=t)).then(1)
                                    .when(pl.col("stable") & (pl.col("ratio")<=1/t) & (pl.col("persist_ratio")<=1/t)).then(-1).otherwise(0).alias("direction"))
                # Consecutive flagged windows are candidate episodes, not independent causal events.
                flags=flags.with_columns((pl.col("direction")!=pl.col("direction").shift(1).over("case_id").fill_null(0)).alias("changed"))
                agg=flags.group_by("case_id").agg(pl.len().alias("windows"),pl.col("stable").sum().alias("stable_windows"),
                    (pl.col("direction")==1).sum().alias("improvements"),(pl.col("direction")==-1).sum().alias("regressions"),
                    ((pl.col("direction")==1)&pl.col("changed")).sum().alias("improvement_episodes"),
                    ((pl.col("direction")==-1)&pl.col("changed")).sum().alias("regression_episodes"))
                pieces.append(agg.join(cases.select("case_id",*KEY),on="case_id",validate="1:1").drop("case_id")
                             .with_columns(pl.lit(year).alias("year"),pl.lit(stratum).alias("stratum"),pl.lit(t).alias("threshold")))
                if t==1.3:
                    ev=flags.filter((pl.col("direction")!=0)&pl.col("changed")).join(ix.select("j","sha","date"),on="j",validate="m:1").join(cases.select("case_id",*KEY),on="case_id",validate="m:1").select(*KEY,"sha",pl.col("date").cast(pl.Datetime("us","UTC")),"direction","ratio","persist_ratio")
                    event_rows.append(ev.with_columns(pl.lit(year).alias("year"),pl.lit(stratum).alias("stratum")))
    d=write(out,"pandas_window_case_exposure",pl.concat(pieces))
    write(out,"pandas_window_coverage",coverage)
    if event_rows:
        events=pl.concat(event_rows)
        # Optional exact SHA metadata join; do not infer attribution from a title.
        paths=sorted((raw/"pandas").glob("*/data/commit_info.parquet"))
        if len(paths)==1:
            metadata=pl.read_parquet(paths[0]).select("sha","title","pr")
            events=events.join(metadata,on="sha",how="left",validate="m:1")
        write(out,"pandas_window_episode_candidates",events)
    # Match exact name/hash/parameter across years. Strata may differ;
    # strict sensitivity also matches environment/break signature.
    result=[]
    for match_scope, keys in [("workload",KEY),("workload_and_environment",[*KEY,"stratum"])]:
        common=d.group_by(keys).agg(pl.col("year").n_unique().alias("years")).filter(pl.col("years")==2).select(keys)
        if common.is_empty():continue
        matched=d.join(common,on=keys,validate="m:1")
        counts=["windows","stable_windows","improvements","regressions","improvement_episodes","regression_episodes"]
        cases=matched.group_by("year","threshold",*KEY).agg(*[pl.col(k).sum() for k in counts])
        cases=cases.with_columns(*[(pl.col(k)/pl.col("windows")).alias(k+"_rate") for k in counts[1:]])
        names=cases.group_by("year","threshold","name").agg(*[pl.col(k+"_rate").mean() for k in counts[1:]])
        metrics=names.group_by("year","threshold").agg(pl.len().alias("benchmarks"),*[pl.col(k+"_rate").mean() for k in counts[1:]])
        totals=cases.group_by("year","threshold").agg(pl.len().alias("cases"),*[pl.col(k).sum() for k in counts])
        strata_counts=matched.group_by("year","threshold").agg(pl.col("stratum").n_unique().alias("strata"))
        result.extend(metrics.join(totals,on=["year","threshold"],validate="1:1")
                      .join(strata_counts,on=["year","threshold"],validate="1:1")
                      .with_columns(pl.lit(match_scope).alias("scope"),
                          (pl.col("improvements")/pl.col("stable_windows")).alias("pooled_improvements_per_stable_window"),
                          (pl.col("regressions")/pl.col("stable_windows")).alias("pooled_regressions_per_stable_window")).to_dicts())
    write(out,"pandas_matched_year_rates",result)
    return coverage,result


def development(out):
    d=pl.read_parquet(ROOT/"analysis/census/public/project_month.parquet")
    # no inferred zero for missing project/month; month is a calendar label,
    # not necessarily the interval in which a particular release was developed.
    cols=["project","month","commits","assisted_ai","visible_ai","prs_merged","prs_marked","release_tags"]
    d=d.filter(pl.col("project").is_in(["pandas","polars","duckdb","clickhouse","scikit-learn"])).select(cols)
    d=d.with_columns(pl.col("month").dt.strftime("%Y-%m"))
    panel=pl.read_parquet(out/"local_convergence.parquet") # use observed calendar range
    months=panel["month"].unique().sort()
    grid=pl.DataFrame({"project":["pandas","polars","duckdb","clickhouse","scikit-learn"]}).join(pl.DataFrame({"month":months}),how="cross")
    join=grid.join(d,on=["project","month"],how="left",validate="1:1").with_columns(pl.col("commits").is_not_null().alias("observed"))
    write(out,"development_month_coverage",join)
    local=pl.read_parquet(out/"local_monthly_panel.parquet")
    local=local.join(join,on=["project","month"],how="left",validate="m:1")
    write(out,"local_performance_development_panel",local)
    return join.group_by("project").agg(pl.col("observed").sum().alias("observed_months")).sort("project").to_dicts()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path,default=ROOT/"data/derived/performance-temporal")
    p.add_argument("--data",type=Path,default=ROOT/"data/derived/external-benchmarks")
    p.add_argument("--raw",type=Path,default=ROOT/"data/raw/external-benchmarks")
    p.add_argument("--run",type=Path,default=ROOT/"data/benchmark-local/dataframe-v1/monthly-run-01")
    a=p.parse_args(); a.out.mkdir(parents=True,exist_ok=True)
    sha,rates,aa,convergence=local_campaign(a.run,a.out)
    print("Local analysis complete",flush=True)
    total,selected,periods=clickhouse(a.data,a.out)
    print("ClickHouse analysis complete",flush=True)
    coverage,pandas=pandas_windows(a.data,a.out,a.raw)
    print("pandas window analysis complete",flush=True)
    dev=development(a.out)
    report=dict(raw_sha256=sha,local_aa=aa,clickhouse_records=total,clickhouse_monotone_records=selected,
                pandas_strata=len(coverage),pandas_rates=pandas,development_coverage=dev,
                distinction="Controlled local measurements; separately source-audited archive candidates; no causal estimand.")
    (a.out/"summary.json").write_text(json.dumps(report,indent=2,allow_nan=False)+"\n")
    print(a.out)

if __name__=="__main__":
    main()
