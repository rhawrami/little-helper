# External performance analysis — follow-up, 2026-12-21

Follows [the first public archive acquisition](performance_public_snapshot_2026-12-21.md).
All analyses use published results; no timed workers ran locally.
The panels are descriptive external evidence, not identification of AI effects.

## Reproduce and inspect

Additional pinned acquisition: the full legacy pandas ASV repository archive
(334 MiB compressed) and six GitHub implementation-file commit histories
for H2O (DuckDB R/Python, Polars Python, groupby/join).
All seven new artifacts are present and hashed in
`data/manifests/external-benchmarks-followup-2026-12-21.json`.

```bash
.venv/bin/python scripts/collect-external-benchmarks.py \
  --plan config/benchmarks/external-followup-2026-12-21.json \
  --manifest data/manifests/external-benchmarks-followup-2026-12-21.json
.venv/bin/python scripts/analyze-external-clickhouse.py
POLARS_MAX_THREADS=4 .venv/bin/python scripts/analyze-external-pandas.py
POLARS_MAX_THREADS=4 .venv/bin/python scripts/analyze-external-pandas-legacy.py
.venv/bin/python scripts/analyze-external-pandas-overlap.py
.venv/bin/python scripts/analyze-external-h2o.py
.venv/bin/python -m pytest tests/test_external_analysis.py -q
```

Outputs live under `data/derived/external-benchmarks/` (legacy pandas in
`pandas-legacy/`). All source files remain unchanged. The pandas stage
writes compact per-environment timing partitions and can be reused with
`--reuse-stage`. No upstream code is executed. Tests cover the checksum
policy, environment signature and parameter identity across reordered
parameter grids; all three pass.

## 1. ClickHouse: qualify a common query basket

Source: pinned ClickBench archive; [versions methodology](https://github.com/ClickHouse/ClickBench/blob/a4a6f09fcc3fe7bf2725f31039482a76ce40cdd4/versions/README.md).
We cross-checked the 349 generated SQL strings, order and dataset assignment
against all 11 SQL files and the runner's actual QUERY_ORDER, then mapped
the per-query minimum versions. All match. In the Nov 2022–Dec 2026 window,
exclude master, require a dotted four-part release equal to actual version,
same reported c7a.4xlarge and six positive repeats in every selected version.
There are 54 release records and 208 common query slots, across 10 datasets:

| Dataset | Common queries |
|---|---:|
| mgbench | 15 |
| SSB | 13 |
| hits | 42 |
| UK | 3 |
| ontime | 11 |
| taxi | 4 |
| coffeeshop | 6 |
| TPC-H | 11 |
| TPC-DS | 69 |
| JOB | 34 |
| JSONBench | 0 |

Baseline: version 22.9.7.34, upstream reported release date Dec 16 2022.
First-run timing is the first reported value (not a measured cache-state
assertion); hot is the median of exactly runs 2–6. Use geometric mean
of per-query ratios; alternatively equal weight each dataset and its
queries, or hits-only. Last available release record per calendar year
(**not the annual max**, not imputed month-midpoint versions):

| Year | Equal-query hot | Equal-dataset hot | Hits hot | Equal-query first | Equal-dataset first |
|---|---:|---:|---:|---:|---:|
| 2022 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 |
| 2023 | 1.49 | 1.52 | 1.45 | 1.23 | 1.30 |
| 2024 | 1.88 | 1.75 | 1.74 | 1.55 | 1.53 |
| 2025 | 3.57 | 2.66 | 2.19 | 2.31 | 1.98 |
| 2026 | 7.64 | 3.85 | 4.96 | 4.33 | 2.71 |

The acceleration remains visible in the weighting/cache sensitivities,
but its magnitude is very different. JOB hot is 40.14x, TPC-DS 12.98x,
TPC-H 10.75x, versus SSB 1.36x and UK 1.41x; large join workloads heavily
influence the equal-query score. Capability (count of eligible complete
six-repeat queries) is plotted separately; unsupported queries are not zeros.

**Qualification limits.** The archive describes fixed logical fixture
sources and scales but the runner permits subset/slice settings. No per-run
fixture hashes, verified row counts, exact host CPU identity, original
query script SHA or execution timestamp is in each result. Physical
`data_size` varies (hits 14.38 GB to 9.06 GB, for example); this could be
storage compression/layout progress, not evidence of changing row count or
evidence of equal logical fixtures. The runner adjusts the memory-limit
flag based on the engine's default, and may use a different client for
older releases. The current public result validator explicitly notes that
the internet-facing sink accepts unverified submissions and rows can be
merged without manual review. Therefore these are **source-audited candidate
comparisons**, not independently validated exact-hardware measurements.
Current query text and minimum-version files cannot prove each historical
run used the same text. Keep source file hashes, original data and explicit
caveats; verify raw run logs, fixture definitions and release dates before
using this as a headline result. No causal claim.

Tables: `clickhouse_query_audit.parquet`, `clickhouse_qualified_candidate_panel.parquet`,
`clickhouse_qualified_query_ratios.parquet`, `clickhouse_dataset_reported_storage.parquet`,
`clickhouse_capability.parquet`, `clickhouse_analysis.json`.

## 2. pandas: commit-level indices and improvement windows

Acquired all original legacy run JSON and environment YAML files from the
pinned archive, in addition to the 2026 weekly Parquet tables. Treat the
two archives as different measurement generations.

For each archived measurement:
- Key a case by exact benchmark name, version hash, and **actual parameter
  value tuple** (not positional combo ID). Across grid reorders the same
  tuple still maps to the same case. Require a matching definition of
  type time, seconds for primary analysis; timing-name convention only
  in separately labeled sensitivity.
- Hash all recorded package versions, build tags, package manager and
  format excluding only pandas. This ensures the treatment can vary
  while holding observed dependencies fixed. It cannot control GitHub
  Actions physical machine, unrecorded flags or other runtime variability.
- Split at the upstream documented tooling break:
  commit `cae1cd626f89b8c1710789bdb0df249da6a8bba4`, Aug 15 2026,
  asv_runner 0.2.5 → 0.3.1 and GCC 14 → 15. Maintainers report ~5x
  measurement slowdown across 2,237 benchmarks. Do not chain across it.
- For strata with >=20 unique commits, use cases positive at every commit.
  Normalize by median of the first five observations per case; geometric
  mean across parameter cases within each benchmark, then across names
  with equal benchmark weights. Never append piecewise indices into a
  global annual trend. Commit date order is not necessarily a parent-child
  chain, and benchmark start timestamps are retained in staged results.
- A candidate event has >=30% improvement in time ratio across five-commit
  before/after medians, sustained for the next five observations, and
  pre/post window max/min <=1.25. Report strongest case per benchmark per
  stratum, not independent event counts. Check the aggregate index change
  in the window and join the available 2026 commit title and PR number.

| Metric | Legacy (2025–Jan 2026) | Current (Jan–Dec 2026) |
|---|---:|---:|
| Runs with metadata | 989 | 3,157 |
| Recorded environment strata | 26 | 54 |
| Positive candidate timing rows staged (both scopes) | 6,996,265 | 22,635,044 |
| Primary fixed-basket strata | 14 | 36 |
| Primary commits represented | 880 | 2,991 |
| Candidate benchmark/stratum improvement rows | 96 | 76 |

Three legacy commits lacked joinable processed metadata/environment; no
inferred values. Legacy definitions combine the archived definitions with
exact matching hashes from the current definitions table. The 96 and 76
counts are not directly comparable because exposure, definition coverage,
stratum lengths, and eligible workloads differ. Do not interpret as an
annual change in event frequency. In current data, 76 rows map to 33
distinct candidate commit SHAs; 52 rows/22 SHAs have PERF-prefixed titles.

Examples (current, within same recorded environment and hash; five-commit
median pre versus post; title association is not proof of causality):

| Candidate commit | Benchmark | Observed per-case speedup |
|---|---|---:|
| [#65016](https://github.com/pandas-dev/pandas/pull/65016) | Object index get_loc, monotonic increasing | 1,053x (1.078 ms → 1.023 µs) |
| [#63760](https://github.com/pandas-dev/pandas/pull/63760) | PeriodArray → timestamp | 97.1x |
| [#65481](https://github.com/pandas-dev/pandas/pull/65481) | timezone localization | 82.0x |
| [#64493](https://github.com/pandas-dev/pandas/pull/64493) | PeriodArray unit conversion | 31.9x |
| [#64379](https://github.com/pandas-dev/pandas/pull/64379) | timestamp normalization (ZoneInfo) | 25.0x |

The aggregate index in the #65016 window moved only 1.018x, making this
a strong specific candidate; validate semantics/correctness and the exact
PR diff. #63760 is titled an API default unit change, so investigate the
output contract before treating its speedup as like-for-like work.

Broad piecewise index changes are often small (largest legacy stratum
158 commits: 1.010x last-five/first-five). Some current strata have
large common-mode changes (Oct 19–Nov 19: 1.217x over 363 commits;
Oct 12–18: 0.631x across 123 commits) even under same recorded dependency
signature. This reinforces the hardware/CI variability limitation—not a
claim of corresponding pandas-wide improvement or regression.

### Independent rerun calibration across archive generations

The overlap contains 60 shared commits with exactly matching recorded full
environment signatures (excluding pandas). Across 424,380 common positive
case values matching exact benchmark version and parameters, only 30 were
exactly equal and **none** had matching start timestamps. Thus these are
separate benchmark executions, not simply an identical copy of data.

| Same commit, old time / new time | Value |
|---|---:|
| Median case ratio | 1.000 |
| Case 5th–95th percentile | 0.903–1.109 |
| Fraction of case ratios outside 1/1.3 to 1.3 | 2.72% |
| Median equal-benchmark commit aggregate ratio | 1.001 |
| Aggregate 5th–95th percentile across 60 commits | 0.960–1.043 |
| Aggregate min–max | 0.873–1.066 |

These are empirical rerun distributions, not confidence intervals, and
cases are correlated. They quantify why a single timing ratio—even 30%—is
insufficient alone. The persistence/dispersion criteria above are heuristic,
not false-discovery control; independent reruns and PR review are next.
The overlap does not authorize stitching different environment strata into
one stable long-term curve.

Tables: `pandas_piecewise_index.parquet`, `pandas_piecewise_summary.parquet`,
`pandas_environments.parquet`, `pandas_case_definitions.parquet`,
`pandas_improvement_candidates.parquet`, `pandas_analysis.json`;
corresponding legacy tables in `pandas-legacy/` plus
`overlap_case_matches.parquet`, `overlap_by_commit.parquet`,
`overlap_equal_benchmark_commit_ratios.parquet`, `overlap_calibration.json`.

## 3. H2O: matched DuckDB–Polars convergence

Only stable labeled DuckDB and Polars variants, not duckdb-latest. Pair on
reported machine type, node, batch, task, dataset ID, input row count,
question, cache flag, on-disk flag and repeat number. Require one record per
engine, finite positive times, identical output dimensions and matching
numeric aggregate checks (component-wise rel_tol 1e-6 or abs_tol .0011 for
rounded checks). These are not full output comparisons; no raw data or
runtime workload rerun. Strict pair max lag 24h, sensitivity max 7 days.
Keep repeat 1 and repeat 2 separate; primary uses repeat 2, cache=true,
on_disk=false. This is a configuration flag, **not proof of fully resident
input**.

4,099 matched pairs across 31 reported host/batches; 9,798 groups lack one
engine and 12 paired groups fail shape/checksum. Collapse multiple matching
batches by median within version pair/case. Require canonical default 10M
fixture for each included task (exclude partial special-fixture reruns).
Use fixed case intersection across eligible version pairs, with separate
node/machine labels; do not carry values forward. Per scope,
geometric mean(DuckDB seconds / Polars seconds) indicates direction;
geometric mean(max(r,1/r)) measures absolute gap, so wins/losses cannot cancel.
Separate per-size panels are available.

Full-span **cross-protocol diagnostics** (not qualified historical effects):

| Machine | Task | Common cases | First gap | Last gap |
|---|---|---:|---:|---:|
| c6id.metal | All | 112 | 3.36x | 3.46x |
| c6id.metal | Groupby | 98 | 2.81x | 3.45x |
| c6id.metal | Join | 14 | 11.83x | 3.48x |
| c6id.4xlarge | All | 85 | 2.11x | 2.29x |
| c6id.4xlarge | Groupby | 70 | 1.83x | 2.39x |
| c6id.4xlarge | Join | 15 | 4.10x | 1.89x |

Metal first-last Oct 2023–Nov 2026, 8 version-pair episodes;
4xlarge Jun 2025–Jul 2026, 5 episodes. These are not clean software-only
trends. In particular current DuckDB CTAS+count executes different
materialization work than Polars streaming collect; current Polars scans
a memory-mapped IPC file even in nominal on_disk=false cases. Types,
categorical encoding, thread policy and source version differ.

### Protocol history materially changes interpretation

The [pinned H2O repo](https://github.com/duckdblabs/db-benchmark/tree/8bcbaa3bd952a14a236b2fe42dc3c3aea486c6fd)
and recovered file histories reveal, among others:
- Jun 27 2024: Polars string-view/rechunk changes.
- Feb 2025: DuckDB temp-table/enum and Polars spill-directory changes.
- Oct 1 2025: DuckDB aggregation SQL changes.
- Apr 16 2026: DuckDB storage compatibility setting change.
- Jun 23 2026: DuckDB R → Python conversion.
- Jul 21 2026: Polars streaming join/groupby changes.
- Oct 30 2026: Polars script updates.

There are no result-level benchmark repo SHAs. Use the date of each script
commit as an approximate protocol boundary, exclude cutover day and
straddling pairs. The coarse major-era panel is only a sensitivity;
the strict panel also splits at **every** archived implementation-file
commit, regardless of title. This is conservative, may over-split, and
assumes the run was near the source commit date (not proven). The script
history is capped at 100 commits per file; all six returned fewer than 100.

Under strict split, only **three longitudinal points** remain (15 matched
join cases on c6id.4xlarge, Oct 2025–Apr 2026), none for groupby or a whole
basket. Their geomean DuckDB/Polars ratio falls from 4.35 to 4.25 to 2.04,
consistent with convergence for this specific segment. Cannot generalize
to the full libraries or attribute the change to AI. This is the most
defensible candidate convergence series in these data; the larger panel
is evidence of changing user workflows and benchmark implementations,
not software release effects alone.

Tables: `h2o_matched_pairs.parquet`, `h2o_common_baskets.parquet`,
`h2o_matched_panel.parquet`, `h2o_matched_sizes.parquet`,
`h2o_protocol_era_panel.parquet`, `h2o_script_history_strict_panel.parquet`,
`h2o_analysis.json`.

## Implications

- ClickHouse has a credible **candidate** acceleration even after
  workload weighting sensitivity, but release/fixture/run authenticity
  verification is still required.
- pandas has promising specific performance change candidates and a
  same-commit repeatability baseline; broad annual indices and event
  rates require common workload exposure, controlled environments/hosts,
  comparable date windows and PR-level validation.
- H2O exposes why our custom benchmark is necessary: matching host, time,
  versions and numeric checks does not remove changes to benchmark code.
  Extend our matched workload basket for joins and larger data sizes, and
  keep the API/output and threads/representation contract constant.
