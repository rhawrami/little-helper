#!/usr/bin/env python3
"""Piecewise pandas ASV indices with exact package environment and case identities."""
from __future__ import annotations
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import itertools
import json
import math
from pathlib import Path
import re
import shutil
import tarfile
import tomllib
import polars as pl

ROOT=Path(__file__).resolve().parents[1]

def digest(x):return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def as_date(v):return datetime.fromtimestamp(v/1000,timezone.utc) if v else None

def environment_table(p):
    e=pl.read_parquet(p/'envs.parquet').filter(pl.col('package')!='pandas').sort('sha','format','manager','package','version','build')
    groups=e.group_by('sha').agg(pl.struct('format','manager','package','version','build').alias('items'))
    runs=pl.read_parquet(p/'runs.parquet').sort('date','sha').with_row_index('i')
    breaks=[]
    with tarfile.open(next(p.parent.parent.glob('*.tar.gz'))) as t:
        for m in t:
            if m.name.endswith('/asv_runner/breaks.toml'):
                breaks=tomllib.loads(t.extractfile(m).read().decode())['break'];break
    date_by_sha=dict(zip(runs['sha'],runs['date']))
    dates=sorted(date_by_sha[x['sha']] for x in breaks if x['sha'] in date_by_sha)
    env_rows=[]
    for sha,items in groups.iter_rows():
        env_rows.append({'sha':sha,'environment':digest(items),'break_era':sum(date_by_sha[sha]>=d for d in dates),'packages':len(items)})
    env=pl.DataFrame(env_rows).join(runs.select('sha','date','i'),on='sha',validate='1:1').with_columns(pl.concat_str('environment',pl.col('break_era').cast(pl.String),separator=':').alias('stratum'))
    assert env.height==runs.height
    return env,breaks

def grid_mapping(p):
    defs=pl.read_parquet(p/'benchmark_defs.parquet')
    types={}
    for name,version,definition in defs.iter_rows():
        d=json.loads(definition);types.setdefault((name,version),set()).add((d.get('type'),d.get('unit')))
    grids=pl.scan_parquet(str(p/'benchmarks/week=*/data.parquet')).select('name','version',pl.col('params').fill_null('')).unique().collect().sort('name','version','params').with_row_index('grid')
    mappings=[];case_rows=[];ids={}
    for gr,name,version,params in grids.iter_rows():
        # Exact definition match for primary; name convention recorded as sensitivity.
        kind=types.get((name,version))
        if kind and kind!={('time','seconds')}:continue
        if not kind and not name.split('.')[-1].startswith('time_'):continue
        grid=json.loads(params) if params else []
        for combo, vals in enumerate(itertools.product(*grid) if grid else [()]):
            vals=json.dumps(vals,separators=(',',':'))
            key=(name,version,vals)
            if key not in ids:
                ids[key]=len(ids);case_rows.append({'case_id':ids[key],'name':name,'version':version,'parameters':vals,'definition_verified':kind=={('time','seconds')}})
            mappings.append({'grid':gr,'combo':combo,'case_id':ids[key]})
    return grids,pl.DataFrame(mappings,schema={'grid':pl.UInt32,'combo':pl.Int32,'case_id':pl.UInt32}),pl.DataFrame(case_rows).with_columns(pl.col('case_id').cast(pl.UInt32))

def stage_current(p,out):
    env,breaks=environment_table(p)
    grids,mapping,cases=grid_mapping(p)
    strata=env.group_by('stratum').agg(pl.len().alias('commits'),pl.col('date').min().alias('first'),pl.col('date').max().alias('last')).sort('commits',descending=True)
    env.write_parquet(out/'pandas_environments.parquet');strata.write_parquet(out/'pandas_strata.parquet');cases.write_parquet(out/'pandas_case_definitions.parquet')
    stage=out/'pandas_case_values'
    if stage.exists():shutil.rmtree(stage)
    stage.mkdir()
    actual_rows=0
    for f in sorted(p.glob('benchmarks/week=*/data.parquet')):
        week=f.parent.name
        b=pl.read_parquet(f,columns=['sha','name','version','params','started_at']).with_columns(pl.col('params').fill_null('')).join(grids,on=['name','version','params'],validate='m:1').select('sha','name','grid','started_at')
        v=pl.read_parquet(p/'values'/week/'data.parquet',columns=['sha','name','combo','result']).filter(pl.col('result').is_finite() & (pl.col('result')>0))
        v=v.join(b,on=['sha','name'],validate='m:1').join(mapping,on=['grid','combo'],validate='m:1').join(env.select('sha','i','stratum'),on='sha',validate='m:1').select('stratum','i','case_id','result','started_at')
        actual_rows+=v.height
        for part in v.partition_by('stratum'):
            key=part['stratum'][0].replace(':','_')
            dest=stage/key;dest.mkdir(exist_ok=True);part.drop('stratum').write_parquet(dest/(week+'.parquet'))
    return env,strata,cases,breaks,actual_rows

def indices(out,env,strata,cases):
    panel=[]; summaries=[]; events=[]
    for st,n,first,last in strata.iter_rows():
        if n<20:continue
        d=pl.read_parquet(str(out/'pandas_case_values'/st.replace(':','_')/'*.parquet'))
        if d.select(pl.struct('i','case_id').n_unique()).item()!=d.height:
            raise ValueError(f'duplicate parameter/run observations in {st}')
        ix=env.filter(pl.col('stratum')==st).select('sha','date','i').sort('i').with_row_index('j')
        # Each stratum's commit order; no assumption these are parent-child edges.
        d=d.join(ix.select('i','j'),on='i',validate='m:1').join(cases.select('case_id','name','definition_verified'),on='case_id',validate='m:1')
        for scope in ['verified','time-name-sensitivity']:
            valid=d.filter(pl.col('definition_verified')) if scope=='verified' else d
            fixed=valid.group_by('case_id').agg(pl.col('i').n_unique().alias('n')).filter(pl.col('n')==n).select('case_id')
            if fixed.is_empty():continue
            v=valid.join(fixed,on='case_id',validate='m:1').sort('case_id','j')
            baselines=v.filter(pl.col('j')<5).group_by('case_id').agg(pl.col('result').median().alias('base'))
            v=v.join(baselines,on='case_id',validate='m:1').with_columns((pl.col('base')/pl.col('result')).log().alias('log_speed'))
            # Equal weights per named benchmark, then equal parameter weights inside benchmark.
            nm=v.group_by('i','name').agg(pl.col('log_speed').mean().alias('log_speed'))
            agg=nm.group_by('i').agg(pl.col('log_speed').mean().exp().alias('speedup'),pl.len().alias('benchmarks')).sort('i').join(ix,on='i',validate='1:1').with_columns(pl.lit(st).alias('stratum'),pl.lit(scope).alias('scope'),pl.lit(fixed.height).alias('cases'))
            panel.extend(agg.to_dicts())
            early=agg.head(5)['speedup'].median();late=agg.tail(5)['speedup'].median()
            summaries.append({'stratum':st,'scope':scope,'commits':n,'cases':fixed.height,'benchmarks':agg['benchmarks'][0],'first':first,'last':last,'last5_over_first5':late/early,'first5_median':early,'last5_median':late})
            if scope!='verified':continue
            # Stable 5-commit pre/post windows, 10-commit persistence, with
            # within-window dispersion guard. No claim of single-commit attribution.
            ev=v.sort('case_id','j').with_columns(
                pl.col('result').shift(1).rolling_median(5).over('case_id').alias('pre'),
                pl.col('result').shift(-4).rolling_median(5).over('case_id').alias('post'),
                pl.col('result').shift(-9).rolling_median(5).over('case_id').alias('persist'),
                pl.col('result').shift(1).rolling_max(5).over('case_id').alias('pre_max'),
                pl.col('result').shift(1).rolling_min(5).over('case_id').alias('pre_min'),
                pl.col('result').shift(-4).rolling_max(5).over('case_id').alias('post_max'),
                pl.col('result').shift(-4).rolling_min(5).over('case_id').alias('post_min'),
            ).filter((pl.col('pre_max')/pl.col('pre_min')<=1.25)&(pl.col('post_max')/pl.col('post_min')<=1.25)).with_columns((pl.col('pre')/pl.col('post')).alias('speedup'),(pl.col('pre')/pl.col('persist')).alias('persistent_speedup')).filter((pl.col('speedup')>=1.3)&(pl.col('persistent_speedup')>=1.3))
            # strongest window per name per environment; report one candidate, not count of independent events
            ev=ev.sort('speedup',descending=True).unique(subset=['name'],keep='first',maintain_order=True).join(ix,on=['i','j'],validate='m:1').join(cases.select('case_id','version','parameters'),on='case_id',validate='m:1').with_columns(pl.lit(st).alias('stratum'))
            events.extend(ev.select('stratum','name','version','parameters','sha','date','j','speedup','persistent_speedup','pre','post').to_dicts())
    pl.DataFrame(panel).sort('stratum','scope','date').write_parquet(out/'pandas_piecewise_index.parquet')
    pl.DataFrame(summaries).write_parquet(out/'pandas_piecewise_summary.parquet')
    if events:pl.DataFrame(events).sort('speedup',descending=True).write_parquet(out/'pandas_improvement_candidates.parquet')
    return summaries,events

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--raw',type=Path,default=ROOT/'data/raw/external-benchmarks');ap.add_argument('--data',type=Path,default=ROOT/'data/derived/external-benchmarks');ap.add_argument('--reuse-stage',action='store_true');a=ap.parse_args()
    p=next((a.raw/'pandas').glob('8*/data'))
    if a.reuse_stage:
        env,breaks=environment_table(p);strata=pl.read_parquet(a.data/'pandas_strata.parquet');cases=pl.read_parquet(a.data/'pandas_case_definitions.parquet');rows=pl.scan_parquet(str(a.data/'pandas_case_values/*/*.parquet')).select(pl.len()).collect().item()
    else:env,strata,cases,breaks,rows=stage_current(p,a.data)
    summaries,events=indices(a.data,env,strata,cases)
    if events:
        meta=pl.read_parquet(p/'commit_info.parquet').select('sha','title','pr')
        e=pl.read_parquet(a.data/'pandas_improvement_candidates.parquet').join(meta,on='sha',how='left',validate='m:1')
        panel=pl.read_parquet(a.data/'pandas_piecewise_index.parquet').filter(pl.col('scope')=='verified')
        by_stratum={x['stratum'][0]:x.sort('j')['speedup'].to_list() for x in panel.partition_by('stratum')}
        import statistics
        ratios=[]
        for row in e.iter_rows(named=True):
            v=by_stratum[row['stratum']]; j=row['j']
            ratios.append(statistics.median(v[j:j+5])/statistics.median(v[j-5:j]))
        e=e.with_columns(pl.Series('aggregate_window_speedup',ratios)).with_columns((pl.col('speedup')/pl.col('aggregate_window_speedup')).alias('relative_to_aggregate_window')).sort('speedup',descending=True)
        e.write_parquet(a.data/'pandas_improvement_candidates.parquet')
        events=e.to_dicts()
    report={'runs':env.height,'strata':strata.height,'timing_rows_staged':rows,'breaks':breaks,'verified_strata':sum(s['scope']=='verified' for s in summaries),'verified_commits':sum(s['commits'] for s in summaries if s['scope']=='verified'),'events':len(events),'largest_strata':sorted([s for s in summaries if s['scope']=='verified'],key=lambda s:-s['commits'])[:10],'top_candidates':sorted(events,key=lambda e:-e['speedup'])[:15]}
    (a.data/'pandas_analysis.json').write_text(json.dumps(report,default=str,indent=2)+'\n');print({k:v for k,v in report.items() if k not in ('largest_strata','top_candidates')})
if __name__=='__main__':main()
