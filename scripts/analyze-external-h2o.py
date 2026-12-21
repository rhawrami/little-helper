#!/usr/bin/env python3
"""Matched H2O results. No execution of upstream code."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import json
import math
from pathlib import Path
import statistics
import polars as pl

ROOT=Path(__file__).resolve().parents[1]
KEYS=['machine_type','nodename','batch','task','data','in_rows','question','cache','on_disk','run']
CASE=['task','data','in_rows','question','cache','on_disk','run']
def geo(vals):
    return math.exp(statistics.mean(math.log(v) for v in vals))

def checksum(a,b):
    # The source prints rounded numeric checks, not full result hashes.
    try:
        x=[float(v) for v in a.split(';')]; y=[float(v) for v in b.split(';')]
        return bool(x) and len(x)==len(y) and all(math.isfinite(i) and math.isfinite(j) and math.isclose(i,j,rel_tol=1e-6,abs_tol=0.0011) for i,j in zip(x,y))
    except (ValueError,AttributeError):return False

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--data',type=Path,default=ROOT/'data/derived/external-benchmarks');ap.add_argument('--raw',type=Path,default=ROOT/'data/raw/external-benchmarks');a=ap.parse_args()
    df=pl.read_parquet(a.data/'h2o_selected_results.parquet').filter(pl.col('solution').is_in(['duckdb','polars'])).with_columns(pl.col('cache','on_disk').str.to_lowercase(),pl.col('time_sec').cast(pl.Float64,strict=False))
    groups=defaultdict(lambda:defaultdict(list))
    for r in df.iter_rows(named=True):
        if r['run'] in ('1','2') and r['cache']=='true' and r['on_disk'] in ('true','false'):
            groups[tuple(r[k] for k in KEYS)][r['solution']].append(r)
    reasons=Counter(); pairs=[]
    for key, g in groups.items():
        if set(g)!={'duckdb','polars'}:reasons['unmatched']+=1;continue
        if any(len(v)!=1 for v in g.values()):reasons['ambiguous_duplicate']+=1;continue
        d,p=g['duckdb'][0],g['polars'][0]
        if not all(isinstance(x['time_sec'],float) and math.isfinite(x['time_sec']) and x['time_sec']>0 for x in (d,p)):
            reasons['invalid_time']+=1;continue
        if any(d[x]!=p[x] or d[x] in (None,'NA','') for x in ['out_rows','out_cols']) or not checksum(d['chk'],p['chk']):
            reasons['shape_or_checksum']+=1;continue
        lag=abs((d['measured_at']-p['measured_at']).total_seconds())/3600
        if lag>168:reasons['over_7_days']+=1;continue
        pairs.append(dict(zip(KEYS,key))|{'duckdb_version':d['version'],'polars_version':p['version'],'duckdb_at':d['measured_at'],'polars_at':p['measured_at'],'lag_hours':lag,'duckdb_seconds':d['time_sec'],'polars_seconds':p['time_sec'],'ratio':d['time_sec']/p['time_sec'],'duckdb_chk':d['chk'],'polars_chk':p['chk'],'out_rows':d['out_rows'],'out_cols':d['out_cols']})
    pl.DataFrame(pairs).write_parquet(a.data/'h2o_matched_pairs.parquet')
    # For each exact version pair and machine, collapse repeat batches for the
    # same case only after pairing. No engine version carried forward.
    result=[]; basket_rows=[]
    for lag_limit in [24,168]:
      for arm in ['1','2']:
       for machine in sorted({x['machine_type'] for x in pairs}):
        for scope in ['all','groupby','join']:
         by=defaultdict(lambda:defaultdict(list))
         for p in pairs:
            if p['lag_hours']>lag_limit or p['on_disk']!='false' or p['run']!=arm or p['machine_type']!=machine or (scope!='all' and p['task']!=scope):continue
            episode=(p['duckdb_version'],p['polars_version'])
            by[episode][tuple(p[k] for k in CASE)].append(p)
         # Require the canonical 10M default fixture for each included task;
         # exclude partial reruns that only cover a large/special fixture.
         required={'groupby':'G1_1e7_1e2_0_0','join':'J1_1e7_NA_0_0'}
         req=[required[scope]] if scope!='all' else list(required.values())
         by={episode:obs for episode,obs in by.items() if set(req).issubset({k[1] for k in obs})}
         # Fixed basket across every observed eligible episode, no sample-size weighting.
         common=set.intersection(*(set(v) for v in by.values())) if by else set()
         for case in sorted(common): basket_rows.append(dict(zip(CASE,case))|{'machine':machine,'lag_limit_hours':lag_limit,'scope':scope})
         if not common:continue
         for (dv,pv), observations in by.items():
            ds=[];ps=[];rs=[];lags=[];dates=[];hosts=set()
            for case in common:
                obs=observations[case]
                ds.append(statistics.median(x['duckdb_seconds'] for x in obs))
                ps.append(statistics.median(x['polars_seconds'] for x in obs))
                rs.append(statistics.median(x['ratio'] for x in obs))
                lags.extend(x['lag_hours'] for x in obs)
                dates.extend(x['duckdb_at'] for x in obs)
                hosts.update(x['nodename'] for x in obs)
            result.append({'machine':machine,'scope':scope,'run':arm,'lag_limit_hours':lag_limit,'duckdb_version':dv,'polars_version':pv,'date':min(dates),'last_date':max(dates),'cases':len(common),'episodes':len(by),'host_count':len(hosts),'max_lag_hours':max(lags),'geomean_ratio_duckdb_over_polars':geo(rs),'geomean_absolute_gap':geo([max(r,1/r) for r in rs]),'duckdb_geomean_seconds':geo(ds),'polars_geomean_seconds':geo(ps)})
    pl.DataFrame(result).sort('machine','scope','run','lag_limit_hours','date').write_parquet(a.data/'h2o_matched_panel.parquet')
    pl.DataFrame(basket_rows).write_parquet(a.data/'h2o_common_baskets.parquet')
    # Detailed fixed basket by workload size for primary run 2, 24h.
    sizes=[]
    for machine in sorted({p['machine_type'] for p in pairs}):
      for task,size in sorted({(p['task'],p['in_rows']) for p in pairs}):
        by=defaultdict(lambda:defaultdict(list))
        for p in pairs:
            if p['machine_type']==machine and p['task']==task and p['in_rows']==size and p['run']=='2' and p['on_disk']=='false' and p['lag_hours']<=24:
                by[(p['duckdb_version'],p['polars_version'])][tuple(p[k] for k in CASE)].append(p)
        common=set.intersection(*(set(v) for v in by.values())) if by else set()
        if not common or len(by)<2:continue
        for (dv,pv),obs in by.items():
            ratios=[statistics.median(p['ratio'] for p in obs[k]) for k in common]
            sizes.append({'machine':machine,'task':task,'in_rows':size,'duckdb_version':dv,'polars_version':pv,'date':min(p['duckdb_at'] for k in common for p in obs[k]),'cases':len(common),'episodes':len(by),'ratio':geo(ratios),'gap':geo([max(r,1/r) for r in ratios])})
    if sizes:pl.DataFrame(sizes).sort('machine','task','in_rows','date').write_parquet(a.data/'h2o_matched_sizes.parquet')
    # Repository-history sensitivity: source dates are not execution provenance.
    # Deliberately split at major changes and exclude cutover calendar days.
    cuts=['2024-06-27','2025-02-06','2026-06-23','2026-07-21','2026-10-30']
    eras=['pre-2024-06-27','2024-06-28_to_2025-02-05','2025-02-07_to_2026-06-22','2026-06-24_to_2026-07-20','2026-07-22_to_2026-10-29','after-2026-10-30']
    era_panel=[]
    for machine in sorted({p['machine_type'] for p in pairs}):
      for era in eras:
       for scope in ['all','groupby','join']:
        by=defaultdict(lambda:defaultdict(list))
        for p in pairs:
            if p['machine_type']!=machine or p['run']!='2' or p['on_disk']!='false' or p['lag_hours']>24 or (scope!='all' and p['task']!=scope):continue
            dates=[str(p['duckdb_at'].date()),str(p['polars_at'].date())]
            if any(d in cuts for d in dates):continue
            labels=[eras[sum(d>cut for cut in cuts)] for d in dates]
            if labels!=[era,era]:continue
            by[(p['duckdb_version'],p['polars_version'])][tuple(p[k] for k in CASE)].append(p)
        required={'groupby':'G1_1e7_1e2_0_0','join':'J1_1e7_NA_0_0'}
        req=[required[scope]] if scope!='all' else list(required.values())
        by={episode:obs for episode,obs in by.items() if set(req).issubset({k[1] for k in obs})}
        if len(by)<2:continue
        common=set.intersection(*(set(v) for v in by.values()))
        if not common:continue
        for (dv,pv),obs in by.items():
            ratios=[statistics.median(p['ratio'] for p in obs[k]) for k in common]
            era_panel.append({'machine':machine,'era':era,'scope':scope,'duckdb_version':dv,'polars_version':pv,
              'date':min(p['duckdb_at'] for k in common for p in obs[k]),'cases':len(common),'episodes':len(by),
              'ratio':geo(ratios),'gap':geo([max(r,1/r) for r in ratios]),
              'duckdb_geomean_seconds':geo([statistics.median(p['duckdb_seconds'] for p in obs[k]) for k in common]),
              'polars_geomean_seconds':geo([statistics.median(p['polars_seconds'] for p in obs[k]) for k in common])})
    if era_panel:pl.DataFrame(era_panel).sort('machine','era','scope','date').write_parquet(a.data/'h2o_protocol_era_panel.parquet')
    # Strict sensitivity: split at every archived implementation-file commit,
    # irrespective of title (it may be a harmless change). Do not assert these
    # are the actual scripts run; no result row has a benchmark repository SHA.
    histories=defaultdict(set)
    for f in (a.raw/'h2o/script-history').glob('*.json'):
        task=f.name.split('-')[0]
        for c in json.loads(f.read_text()):
            histories[task].add(c['commit']['committer']['date'][:10])
    strict=[]
    for machine in sorted({p['machine_type'] for p in pairs}):
      for scope in ['all','groupby','join']:
        changes=sorted(histories['groupby']|histories['join'] if scope=='all' else histories[scope])
        if not changes:continue
        by_era=defaultdict(lambda:defaultdict(lambda:defaultdict(list)))
        for p in pairs:
            if p['machine_type']!=machine or p['run']!='2' or p['on_disk']!='false' or p['lag_hours']>24 or (scope!='all' and p['task']!=scope):continue
            dates=[str(p['duckdb_at'].date()),str(p['polars_at'].date())]
            if any(d in changes for d in dates):continue
            labels=[sum(d>cut for cut in changes) for d in dates]
            if labels[0]!=labels[1]:continue
            by_era[labels[0]][(p['duckdb_version'],p['polars_version'])][tuple(p[k] for k in CASE)].append(p)
        for era,by in by_era.items():
            required={'groupby':'G1_1e7_1e2_0_0','join':'J1_1e7_NA_0_0'}
            req=[required[scope]] if scope!='all' else list(required.values())
            by={episode:obs for episode,obs in by.items() if set(req).issubset({k[1] for k in obs})}
            if len(by)<2:continue
            common=set.intersection(*(set(v) for v in by.values()))
            if not common:continue
            for (dv,pv),obs in by.items():
                ratios=[statistics.median(p['ratio'] for p in obs[k]) for k in common]
                strict.append({'machine':machine,'scope':scope,'after_commit_date':changes[era-1] if era else None,'before_commit_date':changes[era] if era<len(changes) else None,'duckdb_version':dv,'polars_version':pv,'date':min(p['duckdb_at'] for k in common for p in obs[k]),'cases':len(common),'episodes':len(by),'ratio':geo(ratios),'gap':geo([max(r,1/r) for r in ratios])})
    if strict:pl.DataFrame(strict).sort('machine','scope','after_commit_date','date').write_parquet(a.data/'h2o_script_history_strict_panel.parquet')
    summary={'strict_history_panel_rows':len(strict),'protocol_era_panel_rows':len(era_panel),'protocol_cut_dates':cuts,'groups':len(groups),'matched_pairs':len(pairs),'matching_batches':len({(p['machine_type'],p['nodename'],p['batch']) for p in pairs}),'rejects':dict(reasons),'panel_rows':len(result),'size_panel_rows':len(sizes),'primary':[r for r in result if r['run']=='2' and r['lag_limit_hours']==24]}
    (a.data/'h2o_analysis.json').write_text(json.dumps(summary,default=str,indent=2)+'\n')
    print({k:v for k,v in summary.items() if k!='primary'})
if __name__=='__main__':main()
