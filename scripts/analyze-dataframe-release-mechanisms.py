#!/usr/bin/env python3
"""Offline release-transition audit; hypotheses, not commit-level attribution."""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from collections import defaultdict
from pathlib import Path
import statistics
import polars as pl

ROOT=Path(__file__).resolve().parents[1]
# Exact references from pandas 3.1.0 notes, not a search over ASV outcomes.
CSV_PRS=(64347,64515,65350,66271,66272,66273,66274,66276,66798,68314,
         65347,65767,66239,66279,66457,66459,66487,68380,
         65283,66277,66619,66756,68379,65353,66278)
OTHER_PRS=(65103,66129,63416,66625,69488,56564,38418,66124,38082,64370,65160,64146)

def pin_diff(old,new,focal):
    return {k:[old.get(k),new.get(k)] for k in sorted(set(old)|set(new))
            if k!=focal and old.get(k)!=new.get(k)}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--run',type=Path,default=ROOT/'data/benchmark-local/dataframe-v1/monthly-run-01')
    ap.add_argument('--out',type=Path,default=ROOT/'data/derived/performance-release-mechanisms')
    a=ap.parse_args();a.out.mkdir(parents=True,exist_ok=True)
    summary=json.loads((a.run/'summary.json').read_text())
    raw=(a.run/'runs.jsonl').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=summary['runs_sha256']:raise ValueError('raw run digest mismatch')
    locks=json.loads((ROOT/'config/benchmarks/dataframe-monthly/wheel-lock-candidates.json').read_text())
    pins={(e['package'],e['version']):e['pins'] for e in locks['environments']}
    obs=defaultdict(list)
    for ln in raw.splitlines():
        r=json.loads(ln)
        if r['status']!='valid' or r['is_duplicate_anchor']:continue
        x=r['worker']['results'][0]
        obs[r['package'],r['version'],r['case_id']].append(x)
    def measurements(key):
        rs=obs[key]
        if len(rs)!=6:raise ValueError(f'missing measurements {key}')
        ds={json.dumps(x['diagnostics'],sort_keys=True) for x in rs}
        # Dtype/route facts must agree across repeats; retain all variants if not.
        return dict(diagnostics=[json.loads(x) for x in sorted(ds)],
                    cpu_equiv=statistics.median(x['metrics']['cpu_core_equivalents'] for x in rs),
                    read_workers=sum(x['metrics']['cgroup_io_read_bytes']>0 for x in rs),
                    input_bytes=rs[0]['input_file_bytes'])
    # Reconstruct paired transitions from the verified raw campaign, not a
    # possibly stale derived CSV. The existing analyzer validates all gates.
    spec=importlib.util.spec_from_file_location("monthly",ROOT/"scripts/analyze-dataframe-monthly.py")
    monthly=importlib.util.module_from_spec(spec);spec.loader.exec_module(monthly)
    _,tables=monthly.analyze(a.run)
    transitions=pl.DataFrame(tables["adjacent_effects"]).sort('project','case','month')
    rows=[]
    for r in transitions.iter_rows(named=True):
        p,c,o,n=(r[k] for k in ('project','case','older','newer'))
        old,new=measurements((p,o,c)),measurements((p,n,c))
        rows.append(r|dict(dependency_changes=json.dumps(pin_diff(pins[p,o],pins[p,n],p),sort_keys=True),
                           old_diagnostics=json.dumps(old,sort_keys=True),new_diagnostics=json.dumps(new,sort_keys=True),
                           wall_cpu_ratio=r['speedup']/r['cpu_speedup']))
    pl.DataFrame(rows).write_parquet(a.out/'transition_audit.parquet')
    rawp=ROOT/'data/raw/external-benchmarks/pandas'
    meta=pl.read_parquet(next(rawp.glob('*/data/commit_info.parquet')))
    env=pl.read_parquet(ROOT/'data/derived/external-benchmarks/pandas_environments.parquet')
    refs=pl.DataFrame({'pr':list(CSV_PRS+OTHER_PRS),'family':['csv']*len(CSV_PRS)+['other']*len(OTHER_PRS)}).with_columns(pl.col('pr').cast(meta.schema['pr']))
    pr=refs.join(meta,on='pr',how='left').join(env.select('sha','date','stratum'),on='sha',how='left',validate='m:1')
    pr.write_parquet(a.out/'pandas_31_pr_crosswalk.parquet')
    candidates=pl.read_parquet(ROOT/'data/derived/external-benchmarks/pandas_improvement_candidates.parquet')
    # ASV candidate windows are not individual PR causal estimates.
    matches=candidates.join(pr.select('sha','family'),on='sha',how='inner',validate='m:1')
    matches.write_parquet(a.out/'pandas_31_asv_candidate_matches.parquet')
    print(f'{len(rows)} selected transitions; {pr["sha"].is_not_null().sum()}/{refs.height} referenced PRs found in ASV metadata; {matches.height} candidate-window anchors matched')
if __name__=='__main__':main()
