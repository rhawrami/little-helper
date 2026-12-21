# Public benchmark snapshot and coverage audit — 2026-12-21

This is the first acquisition following [the source survey](performance_public_benchmarks.md).
No software was benchmarked locally in this step. The public records are
external evidence, separate from our own fixed-host campaign.

## Reproduce

From the repository root:

```bash
.venv/bin/python scripts/collect-external-benchmarks.py
.venv/bin/python scripts/audit-external-benchmarks.py
```

Use `--inventory-only` for local integrity inventory without network.
Use `--root` / `--raw` and `--out` to select other storage locations.
The frozen [acquisition plan](../config/benchmarks/external-snapshot-2026-12-21.json)
pins Git/Hugging Face revisions and the DuckDB dashboard's content-addressed
export paths. The unversioned article/chart files are snapshot URLs and can
change; the acquisition manifest records bytes, SHA-256 and retrieval
timestamps. Keep the local originals. The pandas legacy LFS data is verified
against its upstream SHA-256 object ID, and HF Parquet sizes against its
tree listing. Re-fetching an unversioned file may produce a different hash.
Git repository archives retain upstream licenses and code; review dataset
and source-specific redistribution terms before republishing them.

- Raw originals: `data/raw/external-benchmarks/` (~745 MiB; gitignored)
- Manifest: `data/manifests/external-benchmarks-2026-12-21.json`
- Rebuildable audit: `data/derived/external-benchmarks/coverage.json`
  and source-specific Parquet tables in the same directory.
- Snapshot verified: **144/144 planned artifacts present**. The plan contains
  the Probabl repository tree only, not its LFS result payloads. The pandas
  legacy archive is the published processed Parquet, not every old ASV JSON
  file or machine environment. These are intentionally scoped acquisitions.
  Data is local; this workflow does not upload to object storage.

## Findings by source

### 1. ClickBench cross-engine archive

Pinned repository commit `a4a6f09fcc3fe7bf2725f31039482a76ce40cdd4`;
720 dated records for the three target families, across 19 variants.
None of these records contains an explicit version field. Do not infer
the installed Python package from the measurement date.

| Variant | Files (all machines) | Measurement coverage |
|---|---:|---|
| DuckDB SQL/native | 77 | Jul 2022–Dec 2026 |
| DuckDB Parquet | 75 | Nov 2022–Dec 2026 |
| DuckDB dataframe | 17 | Sep 2024–May 2026 |
| pandas dataframe | 8 | Sep 2024–Oct 2026 |
| Polars | 80 | Sep 2024–Dec 2026 |
| Polars dataframe | 54 | Nov 2024–Dec 2026 |

Other variants include tuned, partitioned, memory, data lake, Vortex and SQL
routes; the Polars Rust-tuned entries are explicitly distinct from the Python
pilot. These aggregate counts are not independent releases.

The common-looking c6a.metal dataframe configurations have six DuckDB, four
pandas and seventeen Polars records. There is **no exact same-day,
same-machine triple** across those three dataframe variants on any machine.
The native DuckDB c6a.4xlarge series has 17 records over 12 months of the
four-year window, but cannot be joined with pandas on that machine.

Therefore ClickBench is an excellent workload supplement but currently a
weak direct longitudinal convergence dataset. Comparing different days
requires an explicit staleness policy; no such imputation is made here.
Version recovery from historical benchmark invocation logs (if published)
and a query/implementation audit remain necessary. Same archive configuration
does not establish same exact hardware, dependency stack or output contract.

The normalized run and trial tables keep variant, reported machine, run
date and directory date, literal metadata, first/hot repeat labels, null
statuses, raw values, load and storage metadata. First-run labeling does
not assert genuinely evicted OS file caches. Records tagged no-cold are
treated as hot. Treat the December 13, 2026 startup inclusion as a
methodology boundary.

### 2. ClickHouse versions

Same archive: 207 version records, 178 distinct reported release dates
(2012-05-31 to 2026-12-19). All report c7a.4xlarge and 349 query slots.
The generated website query ordering was parsed, so query indices can be
mapped to dataset/query text. Unsupported and failed queries remain null.
Run timestamps are not provided, and release dates are upstream metadata
which should be cross-checked against our release census.

For November 2022–December 2026, excluding the `master` record, there are
54 version records. A conservative **candidate** common basket of 208
queries has at least five positive hot timings for each record. The
exploratory panel uses median hot latency per query/version and the equal
weight geometric mean of ratios to version 22.9.7.34 (2022-12-16).
The last record, 26.12.1.2964 (2026-12-19), has a 7.64x candidate score.

This is **not yet a research result**: verify dataset scales, settings,
historical query substitutions, version dates and any timing protocol
changes before interpreting the magnitude. Same query slot does not by
itself guarantee identical semantics; the raw archive includes compatibility
scripts and minimum-version adjustments. The common basket also selects
surviving workloads and is not necessarily representative of all 349 queries.
No causal attribution. No calendar imputation or comparison to local
single-core timings. The output can be inspected at
`clickhouse_candidate_hot_panel.parquet`.

### 3. pandas

- [HF data revision](https://huggingface.co/datasets/pandas-dev/asv-runner/tree/8eecfad42a00605d9bfe9c2886629b2bc84c31b0)
  contains all 51 weekly benchmark/value partition pairs. The data has
  3,157 unique commit/run records (commit dates 2025-12-30–2026-12-19;
  benchmark start dates 2026-01-04–2026-12-19), 3,715,389 benchmark
  metadata rows and 33,776,835 parameter-combination value rows.
  Values include non-timing metrics and nulls, not 33m independent timings.
  Definitions include version hashes; environment files and per-package
  versions are present. Match `sha,name,combo` to the exact parameters
  and benchmark metadata, then stratify on the version hash, dependencies
  and runner changes. CPU/host invariance remains unproven.
- [Legacy snapshot](https://github.com/pandas-dev/asv-runner/tree/711271889c258d31ada38e4d8051d6271463d4e9):
  fetched the 196,769,501-byte Git LFS processed Parquet and verified its
  upstream hash. It has 7,514,756 rows, 992 unique commits, 1,151 named
  benchmark cases and dates 2025-01-22–2026-01-09. It reports parameter
  strings and results, but does not embed the per-run environment or
  per-case benchmark version in each row. Its dates are commit dates.
  Legacy benchmark definitions/index are also saved; fetch the matching
  raw ASV runs and env files for any selected case before comparing
  across regimes.

The overlap around January 2026 is useful for checking continuity, not for
blindly appending the two archives. No verified 2022–2024 pandas ASV data
in this acquisition. Our own monthly release panel fills that gap.

### 4. scikit-learn

Pinned official ASV repository commit
`2d213454e8168dfabae6256cb5c85fc50a3bdb31`:
764 result files, 763 unique commits, 115 benchmark names and 410,241
parameter-result slots. Benchmark start dates 2020-09-11 to 2024-02-25;
software commits 2019-04-27 to 2024-02-23. Preserve ASV version hashes,
parameter tuples, commit timestamps separately from started-at timestamps,
and environment configuration. 581 files use Python 3.8 and 183 use 3.11.
The documented May 2023 BLAS transition is an explicit break.

The previously assumed continuous series does **not** extend to 2025–26.
The [2026 Probabl/Intel benchmarks](https://github.com/probabl-ai/scikit-learn-benchmarks)
are a different performance project focused on CPU/GPU/backends, not
a continuation of the original ASV series. Its tree was archived, showing
11,556 record files alongside scripts and environment metadata; file sizes
indicate Git LFS pointers. Their payloads were not acquired and are not
counted as observations. See the [project's October 2026 report](https://blog.scikit-learn.org/updates/intel-benchmarks-update/).
Retrospective sklearn runs on our own hardware remain desirable.

### 5. DuckDB and H2O

- DuckDB 2024 retrospective: downloaded the article and all 13 JSON chart
  files (3,677 trace points). These are plotted aggregates/derived values,
  including placeholders, combined operations, normalization and differing
  export formats. Keep trace identity and raw chart JSON; chart points are
  not raw repetitions. The article's controlled 2021–2024 experiment is
  useful external evidence; it is not interchangeable with our host.
- DuckDB developer dashboard: extracted the public Evidence manifest and all
  nine content-addressed Parquet exports without accessing the private
  S3 catalog. `query_times` contains 250,409 query summary rows;
  `geomean_runs` contains 4,603 suite summaries, and 215 distinct reported
  DuckDB version/build labels (not necessarily stable releases). Run dates
  2026-08-15–2026-12-21; commit dates 2026-08-14–2026-12-21.
  Available: precise software SHAs, query hashes, status, verification,
  run and merge dates, min/max/median/mean, warm run count, scale, OS and
  machine labels; join run_id for threads/memory limit. No individual
  repetition vectors from the public summary export. Both DuckDB and
  DuckLake storage modes appear; condition on these and platform fields.
- [H2O/db-benchmark](https://github.com/duckdblabs/db-benchmark) restart:
  captured full repo and time.csv, containing 54,993 rows, of which 20,606
  match DuckDB (including latest variant), Polars or pandas. Version,
  machine, dataset, query, repetition, time, memory, cache and output-check
  fields are available.

| H2O engine variant | Machine type | Rows | Distinct version labels | Dates |
|---|---|---:|---:|---|
| DuckDB | c6id.metal | 6,416 | 13 | Oct 2023–Nov 2026 |
| DuckDB | c6id.4xlarge | 5,453 | 10 | Jan 2025–Nov 2026 |
| DuckDB latest | c6id.metal | 1,280 | 4 | Oct 2023–Sep 2024 |
| Polars | c6id.metal | 4,391 | 13 | Oct 2023–Nov 2026 |
| Polars | c6id.4xlarge | 1,760 | 6 | Jun 2025–Oct 2026 |
| pandas | c6id.metal | 1,306 | 3 | Oct 2023–Feb 2025 |

H2O is stronger than ClickBench for explicitly versioned DuckDB/Polars
comparison. pandas remains too sparse for the recent convergence question.
Condition on data size, workload, function, representation, cache, machine
and output checks before computing a common basket. Do not combine the
DuckDB-latest variant with stable releases. The original H2O pre-2023 archive
has not been acquired in this snapshot.

## Next analytical gates

1. Promote ClickHouse only after comparing the compatibility scripts and query
   definitions, fixture sizes and protocol metadata. Derive a stable-release
   and common-workload panel, plus scope sensitivity.
2. On the pandas partitions, quantify matching benchmark hashes, parameter
   sets and environment strata; crosswalk overlapping Jan 2026 commits.
   Use commit dates and measurement dates separately. Retrieve legacy
   run/environment metadata for selected workloads.
3. Build a matched H2O DuckDB/Polars panel; query-aligned cross-engine
   results without version metadata remain dated observations.
4. Keep the sklearn original and new projects separate, and the DuckDB
   retrospective and current dashboard separate. None is a complete
   November 2022–December 2026 monthly panel.

Do not use the number of benchmark rows as the number of independent
observations. Repeated trials, task parameterizations and repeated results
for a commit are correlated. All observations are descriptive external
performance measures, not direct identification of AI's contribution.
