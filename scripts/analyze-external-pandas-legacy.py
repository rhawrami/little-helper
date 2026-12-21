#!/usr/bin/env python3
"""Recover legacy per-run ASV metadata, index 2025 separately, audit overlapping commits."""
from __future__ import annotations
import argparse
from collections import defaultdict
import importlib.util
import itertools
import json
import math
from pathlib import Path
import shutil
import tarfile
import polars as pl
import yaml

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('pandas_analysis',ROOT/'scripts/analyze-external-pandas.py')
current=importlib.util.module_from_spec(spec);spec.loader.exec_module(current)

def parse_env(text):
    d=yaml.safe_load(text)
    rows=[]
    for item in d['dependencies']:
        if isinstance(item,str):
            name,version,build=item.split('=',2)
            if name!='pandas':rows.append(dict(format='conda-export',manager='conda',package=name,version=version,build=build))
        elif isinstance(item,dict) and 'pip' in item:
            for package in item['pip']:
                name,version=package.split('==',1)
                if name!='pandas':rows.append(dict(format='conda-export',manager='pypi',package=name,version=version,build=None))
        else:raise ValueError('unknown env item')
    return current.digest(sorted(rows,key=lambda x:(x['format'],x['manager'],x['package'],x['version'],x['build'] or '')))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--raw',type=Path,default=ROOT/'data/raw/external-benchmarks');ap.add_argument('--data',type=Path,default=ROOT/'data/derived/external-benchmarks');a=ap.parse_args()
    p=next((a.raw/'pandas').glob('711*/data')); archive=p.parent/'legacy-source.tar.gz'
    out=a.data/'pandas-legacy';out.mkdir(exist_ok=True);stage=out/'pandas_case_values'
    if stage.exists():shutil.rmtree(stage)
    stage.mkdir()
    dates=pl.scan_parquet(p/'results-lfs.parquet').select('sha','date').unique().sort('date','sha').collect().with_columns(pl.col('date').dt.replace_time_zone('UTC')).with_row_index('i')
    assert dates['sha'].n_unique()==dates.height
    bysha={r['sha']:r for r in dates.to_dicts()}
    envs={};types={}
    # Tar order is environment files before the result files; definitions read from
    # separately archived metadata, avoiding a required ordering assumption.
    definitions=json.loads((p/'results/benchmarks.json').read_text())
    for name,d in definitions.items():
        if isinstance(d,dict):types[(name,d.get('version'))]=(d.get('type'),d.get('unit'))
    for name,version,definition in pl.read_parquet(next((a.raw/'pandas').glob('8*/data/benchmark_defs.parquet'))).iter_rows():
        d=json.loads(definition);types[(name,version)]=(d.get('type'),d.get('unit'))
    with tarfile.open(archive) as t:
        for m in t:
            rel=m.name.partition('/')[2]
            if m.isfile() and rel.startswith('data/envs/') and rel.endswith('.yml'):
                envs[Path(rel).stem]=parse_env(t.extractfile(m).read().decode())
            if rel.startswith('data/results/asvrunner/'):break
    ids={};case_rows=[];env_rows=[];errors=[];observations=0
    with tarfile.open(archive) as t:
        for m in t:
            rel=m.name.partition('/')[2]
            if not m.isfile() or not rel.startswith('data/results/asvrunner/') or not rel.endswith('.json') or rel.endswith('machine.json'):continue
            j=json.load(t.extractfile(m));sha=j['commit_hash']
            if sha not in bysha or sha not in envs:
                errors.append(sha);continue
            r=bysha[sha];assert int(r['date'].timestamp()*1000)==j['date']
            st=envs[sha]+':0'
            env_rows.append(r|{'stratum':st,'environment':envs[sha]})
            rows=[]
            for name,v in j['results'].items():
                detail=dict(zip(j['result_columns'],v)); version=detail.get('version')
                typ=types.get((name,version))
                if typ and typ!=('time','seconds'):continue
                if not typ and not name.split('.')[-1].startswith('time_'):continue
                vals=detail.get('result');vals=vals if isinstance(vals,list) else [vals]
                axes=detail.get('params') or []
                combos=itertools.product(*axes) if axes else [()]
                for params,value in zip(combos,vals):
                    if not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0:continue
                    params=json.dumps(params,separators=(',',':'));key=(name,version,params)
                    if key not in ids:
                        ids[key]=len(ids);case_rows.append({'case_id':ids[key],'name':name,'version':version,'parameters':params,'definition_verified':typ==('time','seconds')})
                    rows.append((r['i'],ids[key],float(value),detail.get('started_at')))
            dest=stage/st.replace(':','_');dest.mkdir(exist_ok=True)
            if rows:
                pl.DataFrame(rows,schema={'i':pl.UInt32,'case_id':pl.UInt32,'result':pl.Float64,'started_at':pl.Int64},orient='row').write_parquet(dest/(sha+'.parquet'))
                observations+=len(rows)
    env=pl.DataFrame(env_rows).with_columns(pl.col('i').cast(pl.UInt32));cases=pl.DataFrame(case_rows).with_columns(pl.col('case_id').cast(pl.UInt32))
    strata=env.group_by('stratum').agg(pl.len().alias('commits'),pl.col('date').min().alias('first'),pl.col('date').max().alias('last')).sort('commits',descending=True)
    env.write_parquet(out/'pandas_environments.parquet');cases.write_parquet(out/'pandas_case_definitions.parquet');strata.write_parquet(out/'pandas_strata.parquet')
    summaries,events=current.indices(out,env,strata,cases)
    # Crosswalk exact shared commit / exact benchmark version / exact parameters.
    ce=pl.read_parquet(a.data/'pandas_environments.parquet')
    overlap=env.join(ce,on='sha',suffix='_current',validate='1:1')
    cc=pl.read_parquet(a.data/'pandas_case_definitions.parquet')
    def overlap_rows(root, env, cases, shas):
        rows=[]
        for st in env.filter(pl.col('sha').is_in(shas))['stratum'].unique():
            ix=env.filter((pl.col('stratum')==st)&pl.col('sha').is_in(shas)).select('i','sha')
            df=pl.scan_parquet(str(root/'pandas_case_values'/st.replace(':','_')/'*.parquet')).join(ix.lazy(),on='i').collect().join(cases.select('case_id','name','version','parameters'),on='case_id')
            rows.append(df.select('sha','name','version','parameters','result','started_at'))
        return pl.concat(rows)
    shas=overlap['sha'].to_list()
    old=overlap_rows(out,env,cases,shas);new=overlap_rows(a.data,ce,cc,shas)
    match=old.join(new,on=['sha','name','version','parameters'],suffix='_current',validate='1:1')
    match=match.with_columns((pl.col('result')/pl.col('result_current')).alias('ratio'),(pl.col('result')==pl.col('result_current')).alias('exact_value_equal'),(pl.col('started_at')==pl.col('started_at_current')).alias('same_measurement_timestamp')).join(overlap.select('sha',(pl.col('environment')==pl.col('environment_current')).alias('same_environment')),on='sha',validate='m:1')
    match.write_parquet(out/'overlap_case_matches.parquet')
    summary=match.group_by('sha','same_environment').agg(pl.len().alias('matched_cases'),pl.col('exact_value_equal').sum().alias('exact_values'),pl.col('same_measurement_timestamp').sum().alias('same_measurement_timestamps'),pl.col('ratio').median().alias('median_old_new_ratio')).sort('sha');summary.write_parquet(out/'overlap_by_commit.parquet')
    report={'raw_commits':env.height,'skipped_missing_metadata':errors,'strata':strata.height,'staged_timing_rows':observations,'verified_strata':sum(s['scope']=='verified' for s in summaries),'verified_commits':sum(s['commits'] for s in summaries if s['scope']=='verified'),'event_candidates':len(events),'overlap_commits':len(shas),'same_environment_commits':overlap.filter(pl.col('environment')==pl.col('environment_current')).height,'exact_case_matches':match.height,'exact_values':match['exact_value_equal'].sum(),'same_measurement_timestamps':match['same_measurement_timestamp'].sum(),'largest_strata':sorted([s for s in summaries if s['scope']=='verified'],key=lambda s:-s['commits'])[:8]}
    (out/'legacy_analysis.json').write_text(json.dumps(report,default=str,indent=2)+'\n');print(report)
if __name__=='__main__':main()
