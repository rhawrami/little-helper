# MacBook Air M4 results

2026-12-23. All seven planned stages of the [MacBook plan](macbook_benchmarks.md) and two
added ones are timed: 11,712 of 11,712 observations valid, with no thermal pressure or
swapping recorded.
These are one machine's results. Never pool them with the desktop's.

**Stage 1 failed its noise limit.** The limit agreed beforehand was to stop if fewer
than 7 of 9 same-version ratios were within 5% of 1; stage 1 got 3. After seeing that,
the owner asked to run every remaining stage anyway. Both timing arms were run, so
neither was picked by its result.

## Can each stage be trusted?

| Stage | Runs | Same-version ratios within 5% | Median spread | Last block / first |
|---|---:|---:|---:|---:|
| Dataframe monthly (first use) | 1,998 | **3 of 9** | 2.8% | 0.984 |
| JSON runtime probe | 960 | none planned | 1.7% | 1.012 |
| Dataframe runtime probe | 432 | none planned | 1.0% | 0.982 |
| JSON monthly, first use | 2,460 | 24 of 25 | 2.3% | **0.775** |
| JSON monthly, hot runtime | 2,460 | 25 of 25 | 1.2% | 0.998 |
| Dataframe expanded, first use | 702 | 8 of 9 | 1.6% | 0.986 |
| Dataframe expanded, hot runtime | 702 | 9 of 9 | 1.2% | 1.011 |

- **Dataframe monthly:** do not read version changes from it; use the
  [hot-runtime trends](#monthly-trends-hot-runtime) instead. 1,866 of 1,998 runs read
  more than 1 MiB from disk while timed, and releases that had run recently were
  much faster.
- **JSON first use:** all the drift is in block 1, about 23% slower than the
  others, which agree within about 1.5%. The cause is not established. Dropping block 1
  (a check made after seeing the data) changes the orjson, msgspec and ujson totals by
  less than 0.01, but moves python-rapidjson from 0.98 to 0.93.
- **Hot runtime** is the steadiest arm in both suites.

## Oldest to newest release

Speedup above 1 means the newest release is faster. Geometric mean over cases with equal
weight: nine dataframe cases (four releases per library), five JSON cases (all monthly
releases). These are point estimates without confidence intervals.

| Library | Releases | First use | Hot runtime |
|---|---|---:|---:|
| pandas | 1.5.1 to 3.1.2 | 1.82 | 1.96 |
| Polars | 0.14.28 to 2.2.0 | 1.48 | 1.52 |
| DuckDB | 0.6.0 to 2.0.1 | 1.06 | 1.44 |
| orjson | 3.8.1 to 3.13.0 | 1.18 | 1.28 |
| msgspec | 0.9.1 to 0.23.0 | 1.11 | 1.14 |
| ujson | 5.5.0 to 6.1.0 | 1.11 | 1.12 |
| python-rapidjson | 1.14 to 1.26 | 0.98 | 0.93 |

### Dataframe cases

| Case | pandas first / hot | Polars first / hot | DuckDB first / hot |
|---|---:|---:|---:|
| csv-read-warm | 2.36 / 2.39 | 1.17 / 1.23 | 1.11 / 1.10 |
| parquet-read-warm | 1.75 / 2.05 | **0.60 / 0.32** | 2.06 / 2.12 |
| filter-project | 1.35 / 1.61 | 4.57 / 5.64 | 0.96 / 1.55 |
| filter-topn | 1.41 / 1.47 | 1.20 / 1.16 | 1.14 / 1.21 |
| group-low | 2.21 / 2.26 | 1.43 / 1.74 | **0.54 / 1.24** |
| group-high | 2.23 / 2.47 | 1.34 / 1.53 | **0.56 / 1.24** |
| distinct-pairs | 1.13 / 1.12 | 1.96 / 1.88 | 1.41 / 1.41 |
| join-dimension | 2.94 / 3.20 | 1.23 / 1.25 | 1.35 / 1.36 |
| sales-report-warm | 1.68 / 1.80 | 1.92 / 2.62 | 1.19 / 1.99 |

- **DuckDB's direction depends on the arm.** On group-high, 0.6.0 takes about 27 ms in
  both arms. 2.0.1 takes 48 ms on first use and 21 ms once warm. The higher first-use
  cost is already present in 1.1.3, the next release tested.
- **Polars' Parquet read got slower.** Hot runtime went from 11.7 ms in 0.14.28 to
  37.4 ms in 1.17.1 and 36.7 ms in 2.2.0. The
  [monthly trend](#polars-parquet) places the jump at 0.20.4.

### JSON cases

| Case | orjson first / hot | msgspec first / hot | ujson first / hot | python-rapidjson first / hot |
|---|---:|---:|---:|---:|
| catalog-decode | 1.12 / 1.13 | 0.99 / 0.98 | 1.05 / 1.03 | 0.91 / 0.92 |
| catalog-encode | 1.52 / 1.71 | 1.33 / 1.44 | 1.26 / 1.27 | 0.91 / 0.91 |
| events-filter-ndjson | 1.09 / 1.06 | 1.00 / 0.99 | 1.04 / 1.04 | 0.95 / 0.95 |
| request-decode | 1.31 / 1.10 | 1.00 / 0.97 | 1.00 / 1.02 | 1.19 / 0.90 |
| request-encode | 0.96 / 1.53 | 1.29 / 1.39 | 1.24 / 1.28 | 0.97 / 0.97 |

- Newest releases against the standard library, hot runtime: orjson 4.98x, msgspec
  4.50x, ujson 2.12x, python-rapidjson 1.39x.
- python-rapidjson's loss appears at 1.16. orjson's gains are not steady: the hot total
  falls by about 9 to 10% at 3.11.4 and 3.11.8 and recovers in later releases.

## Monthly trends, hot runtime

Two stages added after reviewing the first seven, under a separate
`protocol-extension.json` (the original file is unchanged). They cover all 108 dataframe
releases: 1,998 of 1,998 observations valid. CSV reading was left out for time.

| Stage | Runs | Same-version ratios within 5% | Median spread | Last block / first |
|---|---:|---:|---:|---:|
| group-high and sales-report-warm | 1,332 | 6 of 6 | 1.4% | 0.971 |
| parquet-read-warm | 666 | 3 of 3 | 1.5% | 1.002 |

No run read more than 1 MiB from disk while timed. The 36 release/case cells shared with
the expanded hot-runtime stage agree within 4%, with a median ratio of 0.999.
**The Parquet case was chosen after seeing Polars' slowdown**, to locate it.

| Oldest to newest speedup | pandas | Polars | DuckDB |
|---|---:|---:|---:|
| group-high | 2.47 | 1.56 | 1.25 |
| sales-report-warm | 1.80 | 2.65 | 2.01 |
| parquet-read-warm | 2.05 | **0.34** | 2.14 |

Largest steps between neighbouring tested releases. Each is over 5% with a paired 95%
interval that excludes 1; intervals are not corrected for the many steps examined.
A step names the pair tested, not the exact release or change responsible.

| Library | Step | Case | Speedup |
|---|---|---|---:|
| pandas | 2.0.3 to 2.1.0 | group-high | 1.21 |
| pandas | 2.3.3 to 3.0.0 | parquet / group-high / sales report | 2.04 / 1.85 / 1.47 |
| pandas | 3.0.6 to 3.1.1 | group-high / sales report | 1.11 / 1.14 |
| DuckDB | 1.1.3 to 1.2.0 | parquet / sales report | 1.49 / 1.14 |
| DuckDB | 1.2.2 to 1.3.0 | parquet / sales report | 1.26 / 1.48 |
| DuckDB | 1.3.2 to 1.4.1 | group-high | 1.15 |
| DuckDB | 1.5.6 to 2.0.0 | sales report | 1.18 |
| Polars | 0.19.19 to 0.20.4 | parquet | **0.28** |
| Polars | 0.20.31 to 1.1.0, then 1.5.0 | parquet | 1.23, then 1.52 |
| Polars | 0.20.26 to 0.20.31 | group-high | 0.76 |
| Polars | 1.1.0 to 1.5.0 | sales report | 1.44 |
| Polars | 1.25.2 to 1.27.1 | sales report | 0.85 |
| Polars | 1.44.2 to 2.0.0 | sales report | 1.27 |

### Polars Parquet

Median time was about 12 ms through 0.17, 19 ms in 0.19.19, 67 ms in 0.20.4 and 82 ms in
0.20.26. It recovered to 39 ms by 1.5.0 and has stayed at 35 to 41 ms since.

A small one-off diagnostic (10 repeats, one thread, outside the harness) split the time:

| Polars | Read, ms | Convert to Arrow, ms |
|---|---:|---:|
| 0.19.19 | 17.7 | 0.1 |
| 0.20.4 | 63.2 | 0.1 |
| 1.17.1 | 24.8 | 10.6 |
| 2.2.0 | 23.7 | 11.7 |

So the 0.20.4 jump is in the read itself. In the two later releases, about a third of the
time is conversion, nearly all of it for the two text columns; work that stays inside Polars
would not pay that. Which code change caused the jump has not been investigated. This is one
file, one thread and one machine.

## Limits

- JSON first-use and hot-runtime times are not comparable in absolute terms: a hot
  observation times a batch of operations. Speedups within an arm are fine.
- The desktop has only timed dataframe monthly, the stage that failed here, so there is
  no sound two-machine comparison yet. Its own results also report disk reads during
  timing and may share part of the problem.
- Raw runs and per-stage reports stay out of Git, in
  `data/benchmark-local/macbook-air-m4/runs/`.
