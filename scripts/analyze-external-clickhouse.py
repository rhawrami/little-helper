#!/usr/bin/env python3
"""Audit the archived version sweep; candidate panels, not verified causal results."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import tarfile
import polars as pl

ROOT=Path(__file__).resolve().parents[1]
def geo(xs):return math.exp(statistics.mean(math.log(x) for x in xs))
def vkey(s):return tuple(int(x) for x in s.split('.'))
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--raw',type=Path,default=ROOT/'data/raw/external-benchmarks');ap.add_argument('--data',type=Path,default=ROOT/'data/derived/external-benchmarks');a=ap.parse_args()
    content={}
    with tarfile.open(next((a.raw/'clickbench').glob('*.tar.gz'))) as tar:
        for m in tar:
            p=m.name.partition('/')[2]
            if m.isfile() and (p.startswith('versions/queries/') or p in ('versions/run-version.sh','versions/apply-minvers.py','versions/create/create.sh','versions/README.md','versions/check-result.py','versions/fetch-results.sh','versions/prepare-data/prepare.sh','versions/run-benchmark.sh','versions/cloud-init.sh.in')):
                content[p]=tar.extractfile(m).read().decode()
    order=re.search(r'^QUERY_ORDER="([^"]+)"',content['versions/run-version.sh'],re.M)[1].split()
    generated=pl.read_parquet(a.data/'clickhouse_query_definitions.parquet').sort('query_index')
    audit=[]
    for ds in order:
        sql=[x.strip() for x in content[f'versions/queries/{ds}.sql'].splitlines() if x.strip()]
        mins=[x.strip() for x in content[f'versions/queries/{ds}.minver'].splitlines() if x.strip()]
        assert len(sql)==len(mins)
        for q,m in zip(sql,mins):audit.append({'query_index':len(audit),'dataset':ds,'query_sha256':hashlib.sha256(q.encode()).hexdigest(),'minimum_version':m,'sql':q})
    assert len(audit)==generated.height
    for x,y in zip(audit,generated.iter_rows(named=True)):
        assert x['dataset']==y['dataset'] and x['sql']==y['query'].strip(), (x['query_index'],x['sql'][:80],y['query'][:80])
    pl.DataFrame(audit).write_parquet(a.data/'clickhouse_query_audit.parquet')
    runs=pl.read_parquet(a.data/'clickbench_runs.parquet').filter((pl.col('variant')=='versions') & (pl.col('machine')=='c7a.4xlarge') & (pl.col('release_date')>='2022-11-01') & (pl.col('release_date')<='2026-12-21')).to_dicts()
    runs=sorted([r for r in runs if re.fullmatch(r'\d+\.\d+\.\d+\.\d+',r['reported_version'] or '') and r['reported_version']==r['software_version']],key=lambda r:(r['release_date'],vkey(r['software_version'])))
    paths={r['path'] for r in runs}; measures=defaultdict(dict)
    for r in pl.read_parquet(a.data/'clickbench_trials.parquet').filter(pl.col('path').is_in(paths)).iter_rows(named=True):
        measures[(r['path'],r['query_index'])][r['repetition']]=r['seconds']
    def eligible(run,q):
        vals=measures[(run['path'],q['query_index'])]
        return (q['minimum_version']=='0' or vkey(run['software_version'])>=vkey(q['minimum_version'])) and all(vals.get(i) is not None and vals[i]>0 for i in range(6))
    common=[q for q in audit if all(eligible(r,q) for r in runs)]
    assert common
    def time(run,q,arm):
        v=measures[(run['path'],q['query_index'])];return v[0] if arm=='first' else statistics.median(v[i] for i in range(1,6))
    rows=[]; query_rows=[]
    scopes={'all-query':common,'hits-only':[q for q in common if q['dataset']=='hits'],'all-dataset-balanced':common}
    baseline=runs[0]
    for arm in ['hot','first']:
        for r in runs:
            vals=[]
            for q in common:
                s=time(baseline,q,arm)/time(r,q,arm)
                vals.append((q['query_index'],q['dataset'],s))
                query_rows.append({'version':r['software_version'],'release_date':r['release_date'],'arm':arm,'query_index':q['query_index'],'dataset':q['dataset'],'seconds':time(r,q,arm),'speedup':s})
            d=defaultdict(list)
            for _,ds,s in vals:d[ds].append(s)
            base={'version':r['software_version'],'release_date':r['release_date'],'baseline':baseline['software_version'],'arm':arm}
            for scope,qq in scopes.items():
                if not qq:continue
                value=geo([geo(v) for v in d.values()]) if scope=='all-dataset-balanced' else geo([s for i,ds,s in vals if scope=='all-query' or ds=='hits'])
                rows.append(base|{'scope':scope,'queries':len(qq),'speedup':value})
            for ds,v in d.items():rows.append(base|{'scope':ds,'queries':len(v),'speedup':geo(v)})
    panel=pl.DataFrame(rows).sort('arm','scope','release_date','version');panel.write_parquet(a.data/'clickhouse_qualified_candidate_panel.parquet')
    pl.DataFrame(query_rows).write_parquet(a.data/'clickhouse_qualified_query_ratios.parquet')
    sizes=[]
    for r in runs:
        for ds,v in json.loads(r['data_size_json']).items():
            sizes.append({'version':r['software_version'],'release_date':r['release_date'],'dataset':ds,'reported_storage_bytes':v})
    sz=pl.DataFrame(sizes);sz.write_parquet(a.data/'clickhouse_dataset_reported_storage.parquet')
    # Success rate tracks the changing-capability margin separately from fixed basket.
    coverage=[{'version':r['software_version'],'release_date':r['release_date'],'complete_six_queries':sum(eligible(r,q) for q in audit),'any_valid_queries':r['valid_queries']} for r in runs]
    pl.DataFrame(coverage).write_parquet(a.data/'clickhouse_capability.parquet')
    ends=panel.filter(pl.col('scope').is_in(['all-query','hits-only','all-dataset-balanced'])).with_columns(pl.col('release_date').str.slice(0,4).alias('year')).group_by('scope','arm','year').agg(pl.all().exclude('scope','arm','year').sort_by('release_date','version').last()).sort('scope','arm','year')
    report={'release_records':len(runs),'query_count':len(audit),'common_complete_six':len(common),'common_by_dataset':{ds:sum(q['dataset']==ds for q in common) for ds in order},'baseline':baseline['software_version'],'year_end':ends.to_dicts(),'latest_dataset_scores':panel.filter(pl.col('version')==runs[-1]['software_version']).to_dicts(),'source_hashes':{k:hashlib.sha256(v.encode()).hexdigest() for k,v in content.items()},'qualification':'candidate only: no original run-time SQL/fixture hashes or signed run manifests; public sink accepts internet inserts; memory flag varies with default; data_size is stored bytes, not rows; no proof of host equality'}
    (a.data/'clickhouse_analysis.json').write_text(json.dumps(report,indent=2)+'\n');print(report['release_records'],report['common_complete_six']);print(ends)
if __name__=='__main__':main()
