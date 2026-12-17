"""Build descriptive paired event windows for reviewed policies and instruction files."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date
import math
from pathlib import Path
from statistics import mean

import polars as pl

from aggregate import write_atomic
from little_helper import freeze

COUNT = {"commits", "new_contributors", "prs_opened", "first_pr_accounts"}
RATES = {
    "assisted_ai_per_1000": ("assisted_ai", "nonmerge_commits", 1000),
    "response_share_7d": ("prs_response_7d", "prs_mature_7d", 100),
    "merge_share_30d": ("prs_merged_30d", "prs_mature_30d", 100),
    "prior_issue_share": ("prior_issue_mention", "archived_text", 100),
}
METRICS = tuple(sorted(COUNT)) + tuple(RATES)


def shifted(when, offset):
    index = when.year * 12 + (when.month - 1) + offset
    return date(index // 12, index % 12 + 1, 1)


def ratio(row, outcome):
    if outcome in COUNT:
        return row.get(outcome)
    n, d, scale = RATES[outcome]
    total = row.get(d)
    if not total:
        return None
    if outcome in ("response_share_7d", "merge_share_30d") and row.get("prs_opened") and total < .95 * row["prs_opened"]:
        return None
    if outcome == "prior_issue_share" and row.get("eligible_prs") and total < .95 * row["eligible_prs"]:
        return None
    return row[n] / total * scale


def cohort_vectors(project, zeros, axis, series):
    raw = series.get(project, {})
    return {outcome: [ratio(raw.get(date, zeros), outcome) for date in axis] for outcome in METRICS}


def average(x):
    kept = [n for n in x if n is not None]
    return mean(kept) if kept else None


def base_mean(vectors, outcome, pre):
    return average(vectors[outcome][:pre])


def volume_at_pre(pid, pre_dates, series):
    entries = [series[pid].get(m,{}) for m in pre_dates]
    counts = [row.get("commits",0) for row in entries if row]
    prs = [row["prs_opened"] for row in entries if row.get("prs_opened") is not None]
    if len(counts)<5 or sum(x>0 for x in counts)<4:
        return None
    return mean(counts), mean(prs) if len(prs)>=5 else None


def match(event, index, dates, series, policy_projects, adopted):
    pid = event["project"]
    when = event["date"]
    pre = dates[:6]
    origin = volume_at_pre(pid,pre,series)
    if origin is None:
        return []
    info = index[pid]
    values = []
    for key, candidate in index.items():
        if key == pid or key in policy_projects or candidate["regime"] != info["regime"]:
            continue
        adoption = adopted.get(key)
        if adoption and shifted(when,-6)<=adoption<shifted(when,6):
            continue
        other = volume_at_pre(key,pre,series)
        if other is None or bool(origin[1] is None) != bool(other[1] is None):
            continue
        age = info["age_at_baseline"] != candidate["age_at_baseline"]
        distance = abs(math.log1p(origin[0])-math.log1p(other[0]))+.2*age
        if origin[1] is not None:
            distance += abs(math.log1p(origin[1])-math.log1p(other[1]))
        values.append((distance,key))
    return [key for distance,key in sorted(values)[:5] if distance<=3]


def study(base,scratch):
    cutoff=freeze.study_freeze().at.date()
    index={row["project"]:row for row in pl.read_parquet(base/"projects.parquet").to_dicts()}
    m=pl.read_parquet(base/"project_month.parquet").select(
           "project","month","commits","bot_commits","assisted_ai","prs_opened",
           "prs_response_7d","prs_mature_7d","prs_merged_30d","prs_mature_30d")
    g=pl.read_parquet(scratch/"git_contributor_month.parquet").select("project","month",pl.col("new_alias").alias("new_contributors"))
    a=pl.read_parquet(scratch/"github_account_month.parquet").select("project","month","first_pr_accounts")
    issue=(pl.read_parquet(scratch/"pr_issue_month.parquet").filter(pl.col("cohort").is_in(["first","returning"]))
           .group_by("project","month").agg(pl.col("archived_text","prior_issue_mention","eligible_prs").sum()))
    frame=(m.with_columns((pl.col("commits")+pl.col("bot_commits")).alias("nonmerge_commits"))
           .join(g,on=["project","month"],how="left").join(a,on=["project","month"],how="left")
           .join(issue,on=["project","month"],how="left").with_columns(
               pl.col("new_contributors").fill_null(0),
               pl.when(pl.col("prs_opened").is_not_null()).then(pl.col("first_pr_accounts").fill_null(0))
               .otherwise(None).alias("first_pr_accounts")))
    series=defaultdict(dict)
    for row in frame.iter_rows(named=True):
        series[row.pop("project")][row.pop("month")]=row
    verified=pl.read_parquet(scratch/"policy_events.parquet").to_dicts()
    policy_projects={row["project"] for row in verified}
    other_events=defaultdict(set)
    for record in verified:
        other_events[record["project"]].add(shifted(record["date"],0))
    adopted_rows=pl.read_parquet(scratch/"agent_file_adoption.parquet").to_dicts()
    adopted={row["project"]:row["date"] for row in adopted_rows}
    agent_events=[{**a,"event":"agent-"+a["project"],"kind":"First agent instruction file",
                   "description":"First observed default-branch version of an agent instruction file"}
                  for a in adopted_rows if date(2023,1,1)<=a["date"]<cutoff and a["project"] not in policy_projects]
    rows, registry, control_rows, cases = [],[],[],[]
    for event in verified+agent_events:
        axis=[shifted(event["date"],i) for i in range(-6,6)]
        competing=other_events[event["project"]] - {axis[6]}
        earlier=max((t for t in competing if t<axis[6]),default=date.min)
        later=min((t for t in competing if t>axis[6]),default=cutoff)
        interrupted_pre=earlier>=axis[0]
        controls=[] if interrupted_pre else match(event,index,axis,series,policy_projects,adopted)
        registry.append({"event":event["event"],"project":event["project"],"date":event["date"],
                         "kind":event["kind"],"control_count":len(controls),
                         "post_months":sum(t<min(cutoff,later) for t in axis[7:])})
        treated = cohort_vectors(event["project"],{},axis,series)
        if event["project"] in policy_projects:
            for outcome in METRICS:
                for i, clock in enumerate(axis):
                    value = treated[outcome][i]
                    if clock < min(later,cutoff) and value is not None:
                        cases.append({"event":event["event"],"project":event["project"],"metric":outcome,
                                      "relative_month":i-6,"month":clock,"value":value})
        if len(controls)<3:
            continue
        control_rows.extend({"event":event["event"],"control":x} for x in controls)
        control = [cohort_vectors(p,{},axis,series) for p in controls]
        for outcome in METRICS:
            base_t = base_mean(treated,outcome,6)
            if base_t is None or (outcome in COUNT and base_t<1):
                continue
            eligible=[v for v in control if sum(val is not None for val in v[outcome][:6])>=4]
            if sum(val is not None for val in treated[outcome][:6])<4 or len(eligible)<3:
                continue
            if outcome in COUNT:
                eligible=[v for v in eligible if base_mean(v,outcome,6)>=1]
            if len(eligible)<3:
                continue
            for i, clock in enumerate(axis):
                value = treated[outcome][i]
                if clock>=min(cutoff,later) or i==6 or value is None:
                    continue
                control_value = []
                for v in eligible:
                    base_c = base_mean(v,outcome,6)
                    if v[outcome][i] is not None:
                        control_value.append((v[outcome][i]/base_c-1)*100 if outcome in COUNT
                                             else v[outcome][i]-base_c)
                if len(control_value)<3:
                    continue
                effect = (value/base_t-1)*100 if outcome in COUNT else value-base_t
                estimate = mean(control_value)
                rows.append({"event":event["event"],"project":event["project"],"kind":event["kind"],"metric":outcome,
                             "relative_month":i-6,"month":clock,"treated_change":effect,
                             "matched_change":estimate,"difference":effect-estimate,"control_count":len(control_value)})
    data = pl.DataFrame(rows,infer_schema_length=None)
    summary = (data.group_by("kind","metric","relative_month").agg(
        pl.col("event").n_unique().alias("events"),pl.col("difference").median().alias("median_difference"),
        pl.col("difference").quantile(.25).alias("p25_difference"),
        pl.col("difference").quantile(.75).alias("p75_difference"),
    ).sort("kind","metric","relative_month"))
    for name, result in [("policy_event_month",data),("policy_event_summary",summary),
                          ("policy_case_month",pl.DataFrame(cases,infer_schema_length=None)),
                          ("matched_policy_events",pl.DataFrame(registry,infer_schema_length=None)),
                          ("policy_event_controls",pl.DataFrame(control_rows,infer_schema_length=None))]:
        write_atomic(result,scratch/f"{name}.parquet")
        print(f"{name}: {result.height:,} rows")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base",type=Path)
    parser.add_argument("scratch",type=Path)
    args=parser.parse_args()
    study(args.base,args.scratch)
