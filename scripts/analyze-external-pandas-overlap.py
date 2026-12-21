#!/usr/bin/env python3
"""Same-commit rerun calibration (not estimates of independent sampling errors)."""
import argparse
import json
from pathlib import Path
import polars as pl

ROOT=Path(__file__).resolve().parents[1]
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,default=ROOT/'data/derived/external-benchmarks/pandas-legacy');a=p.parse_args()
    df=pl.read_parquet(a.data/'overlap_case_matches.parquet').filter(pl.col('same_environment'))
    cases=df.select(pl.len().alias('cases'),pl.col('ratio').median().alias('median'),pl.col('ratio').quantile(.05).alias('p05'),pl.col('ratio').quantile(.95).alias('p95'),((pl.col('ratio')>=1.3)|(pl.col('ratio')<=1/1.3)).mean().alias('fraction_outside_factor_1_3')).to_dicts()[0]
    agg=df.group_by('sha','name').agg(pl.col('ratio').log().mean()).group_by('sha').agg(pl.col('ratio').mean().exp().alias('geomean_old_over_new'))
    agg.write_parquet(a.data/'overlap_equal_benchmark_commit_ratios.parquet')
    c=agg.select(pl.len().alias('commits'),pl.col('geomean_old_over_new').median().alias('median'),pl.col('geomean_old_over_new').min().alias('min'),pl.col('geomean_old_over_new').max().alias('max'),pl.col('geomean_old_over_new').quantile(.05).alias('p05'),pl.col('geomean_old_over_new').quantile(.95).alias('p95')).to_dicts()[0]
    report={'case_ratios_old_over_new':cases,'equal_named_benchmark_commit_ratios':c,'interpretation':'same commit, exact case hash and parameter values, same recorded environment; different measurement timestamp; unknown physical host'}
    (a.data/'overlap_calibration.json').write_text(json.dumps(report,indent=2)+'\n');print(report)
if __name__=='__main__':main()
