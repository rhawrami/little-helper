# External longitudinal performance benchmarks

Research snapshot: **2026-12-21**. This supplements the fixed-host dataframe
campaign, rather than replacing it. The sources below were inspected for
published historical results and benchmark protocols; a full raw-data
download, version inventory and comparability audit have not yet been done.
Coverage of all 50 monthly midpoints is not established.

## 1. ClickBench: two distinct data sources

### Cross-engine results archive

[ClickBench](https://benchmark.clickhouse.com/) compares engines on a
100-million-row web analytics dataset with 43 SQL workloads: filters,
aggregations, sorting and combinations thereof. It includes pandas, Polars
and DuckDB, with multiple implementation/storage variants. This is a
particularly useful independent workflow basket, although it is much
larger and more SQL-centric than our sales dataset.

- [Repository and methodology](https://github.com/ClickHouse/ClickBench):
  machine, configuration, implementation scripts and result records.
  The standard cloud configuration described in the README is c6a.4xlarge
  with a 500 GB gp2 EBS volume; there are other machine and storage variants.
- Historical files are retained in date directories beneath each engine's
  results directory. For example, the
  [DuckDB 2026-05-11 result](https://github.com/ClickHouse/ClickBench/blob/main/duckdb/results/20260511/c6a.4xlarge.json)
  includes loading time, size and three timings per query. The sample does
  not explicitly identify a package version; the date is a run date,
  **not a release date**.
- The [website changelog](https://benchmark.clickhouse.com/) records the
  addition of a history view on October 15, 2026, and a December 13, 2026
  change to the cold timing definition to include startup. Treat the latter
  as a protocol boundary, not as a software regression. Historical records
  are also exposed through the [public SQL playground](https://play.clickhouse.com/play?tab=ClickBench).
- Historically the main comparison has selected the latest result by
  system/machine configuration; its relative ranking is not a historical
  speed series. Use absolute raw query times, selecting a single compatible
  configuration at a time. Do not mix Python dataframe, SQL, in-memory and
  out-of-core variants, or pandas/Polars/DuckDB implementation scripts
  without checking result materialization and the input contract.

**Verdict:** collect and audit this archive first for cross-engine
comparison. Before mapping a result onto a released version, recover the
exact package version from explicit metadata, a pinned installation script,
or a verified run manifest/log. If it cannot be recovered, label it as an
unknown-version dated observation. Do not infer the installed version from
the run date. Actual per-library date ranges and comparable record counts
remain to be determined.

### ClickHouse historical-version benchmark

[Versions dashboard](https://benchmark.clickhouse.com/versions/);
[raw results and implementation](https://github.com/ClickHouse/ClickBench/tree/main/versions).

A separate benchmark specifically compares released ClickHouse versions.
The documented runner uses AWS c7a.4xlarge (AMD, 16 vCPUs, 32 GiB),
a 1 TB gp3 volume provisioned at 16,000 IOPS and 1,000 MB/s.
It covers 349 queries across 11 workload groups, including the 43 ClickBench
queries, TPC-H/DS, SSB and log analytics. There is a cold run and at least
five hot repetitions. Unsupported queries are retained as missing.
Version-specific result files live under `versions/results/`; the site's
data preparation associates release dates with results and selects the
latest complete run. The selector is not an exhaustive list of all patch
releases. The runner can use other machine types, which must be checked.

**Verdict:** this is close to our proposed design and is an excellent
candidate for adding ClickHouse as a performance study project. Same
instance type is not identical bare metal, but it is much stronger than a
collection of unrelated public benchmark scores. Build a fixed common query
basket within a machine/protocol stratum. Keep cold and hot timing separate.

## 2. Other existing public results

| Source | Projects | Historical observations and limitations | Utility |
|---|---|---|---|
| [pandas ASV runner](https://github.com/pandas-dev/asv-runner), [Parquet dataset](https://huggingface.co/datasets/pandas-dev/asv-runner), [dashboard](https://pandas.pydata.org/speed/) | pandas | Official per-commit ASV results, published as Parquet. Runner records environments; earlier archives and CI artifact retention need audit. Exact coverage as far back as 2022 is unverified. | High: dense within-project history, broad API coverage |
| [scikit-learn benchmarks](https://github.com/scikit-learn/scikit-learn-benchmarks) | scikit-learn | Daily ASV runs and public historical results. Repository documents a May 22, 2023 transition in Python version and MKL to OpenBLAS. Explicit regime break. | High: ideal extension into ML workflows |
| [DuckDB benchmarks over time](https://duckdb.org/2024/06/26/benchmarks-over-time) | DuckDB | Retrospective 0.2.7–1.0.0 (2021–June 2024) across releases on an M1 MacBook Pro with 16 GB RAM; Python workflows on 5/50 GB data, median of three. | High: historical validation; not our single-core x86 series |
| [DuckDB development benchmarks](https://duckdblabs.github.io/duckdb-dev-dashboard/benchmarks/duckdb/) | DuckDB | Recent per-query benchmark history, including ClickBench, H2O, TPC-H/DS; current dashboard shows 90 days on Ubuntu amd64, 16 vCPU, 32 GiB. Older raw coverage unverified. | High if the underlying archive extends back further |
| [DuckDB Labs db-benchmark](https://duckdblabs.github.io/db-benchmark/), [original H2O benchmark](https://h2oai.github.io/db-benchmark/) | pandas, Polars, DuckDB | Realistic grouped reductions and joins across row counts. H2O project paused in 2021 and resumed under DuckDB Labs in 2023; different machines and protocol eras. Continuous per-release history not yet established. | High as independent workload basket; conditional historical value |
| [BenchBox ClickBench result summaries](https://benchbox.dev/result-summaries/benchmarks/clickbench.html) | pandas, Polars, DuckDB | Published run catalog (64 runs across nine platforms at inspection), versions and environment/tuning/scale metadata. Not necessarily same-host history; pandas represented sparsely. | Medium: structured complementary observations |
| [Polars PDS-H benchmark](https://github.com/pola-rs/polars-benchmark) | Polars and competing engines | 22 decision-support queries; no continuous historical result archive verified. | High for workload design, uncertain for reuse of results |
| [NumPy ASV](https://pv.github.io/numpy-bench/), [SciPy ASV](https://pv.github.io/scipy-bench/) | NumPy, SciPy | Public benchmark dashboards; recent coverage, runner consistency and access to raw historical observations require verification. | High-priority audit for scientific computing |
| [CPython benchmarking-public](https://github.com/faster-cpython/benchmarking-public) | CPython | Public results from development benchmarks; separate free-threaded/build configurations and changes in pyperformance workloads. | High if matched results are recoverable |
| [Rust performance tracker](https://perf.rust-lang.org/) | Rust | Per-commit tracking and stable-release history, including compiler performance; distinguish compile time from runtime benchmarks. | High: compiler extension |
| [LLVM compile-time tracker](https://llvm-compile-time-tracker.com/), [raw data](https://github.com/nikic/llvm-compile-time-data) | LLVM | Historical compile-time observations from 2020; compilation metrics, not speed of resulting binaries. | High: compiler extension |
| [SQLite CPU efficiency](https://sqlite.org/cpu.html) | SQLite | Controlled historical Cachegrind measurements from 2008 through January 2025 over a 30k-statement SQL workload; estimated CPU cycles/instructions rather than actual latency. | High: distinct efficiency measure; never pool directly with wall clock |
| [pgbench results](https://pgbench.github.io/) | PostgreSQL | PostgreSQL 12–18 benchmarked in GitHub Actions; limited workload and variable cloud hosts. | Medium: version coverage, conditional hardware comparability |
| [Apache Arrow Conbench](https://conbench.ursa.dev/) | Arrow/PyArrow | Per-commit infrastructure and structured machine/case metadata; actual public history and coverage unverified. | Medium–high, pending archive audit |
| [Go performance dashboard](https://perf.golang.org/) | Go | Ongoing benchmark uploads; restrict to official comparable runners and consistent benchmarks rather than mixing community results. | Medium–high |
| [PyTorch performance dashboard](https://hud.pytorch.org/benchmark/compilers) | PyTorch | Nightly compiler benchmark series on A100-class configurations; some reported metrics are relative to eager execution, not absolute latency. | Medium–high for separately studied GPU/compilation workloads |

Most of these projects (pandas, scikit-learn, NumPy, SciPy, CPython,
Rust, LLVM, SQLite, PostgreSQL, Arrow, Go, PyTorch) are already in
`config/projects/`. DuckDB and Polars are included in the performance
pilot; ClickHouse is an additional candidate.

## 3. Acquisition and integration proposal

Download immutable snapshots of raw result files and the associated
benchmark code/definitions. Record source URL, retrieval time, upstream
commit SHA or snapshot identifier, SHA-256 and applicable usage terms in the
manifest, consistent with the existing collection design. Preserve originals.

Suggested canonical dimensions:

- Project, package/build version, software commit, release timestamp,
  measurement timestamp (different fields, nullable when unknown).
- Benchmark source, workload ID, query/code hash, fixture identity, scale,
  schema, output contract and correctness status where available.
- Runner identity, CPU model, VM type, vCPU/thread count, RAM, storage,
  OS/kernel, dependency versions, build flags, engine and session settings.
- Cache/warmup and materialization protocol, instrumentation, repetition,
  raw latency/throughput/resource values, units, status and missing reason.
  Loading time and storage size remain separate measures.

First produce an inventory by library, year/month, workload, variant,
explicit version availability, machine and protocol regime. Quantify
missingness and overlap before deciding whether a 2022–2026 comparison is
defensible. Check underlying query/implementation changes and exact versions
of dependencies; if metadata is unavailable, distinguish unknown from
confirmed sameness.

Produce **source-specific** performance panels, fixed eligible workloads
over the relevant comparison window, separate machine and protocol strata,
and raw distributions as well as relative performance. Calendar plots
should distinguish release date from measured date. Observational series
where software version is unknown cannot be attached to the release panel.
Carrying the last observation forward must not create artificial independent
observations; represent stale versions explicitly. Missing/failed/unsupported
cases are not zero, and changing workload membership cannot mechanically
change the aggregate. Use geometric means of matched latency ratios for
equal-weight aggregates, not sums mixing task units or changing weights.

For cross-library convergence, use absolute comparable latency within one
source and workload; then compute slowest/fastest ratios as in the existing
local report. For comparisons across benchmarks/hardware, normalize each
series to its own fixed baseline. Never combine raw wall clock on different
hardware or combine throughput and estimated CPU-cycle measurements.

Priorities:
1. ClickBench archived cross-engine results and ClickHouse versions: extract
   date/version coverage, select truly comparable query and machine strata.
2. pandas ASV Parquet and scikit-learn ASV: inspect raw schema, environment
   and benchmark evolution; estimate the achievable historical window.
3. DuckDB retrospective and developer history; H2O/db-benchmark as workload
   coverage and additional evidence. Then NumPy, SciPy, CPython, SQLite,
   Rust, LLVM and other already-enumerated projects where data permits.

External histories may substantially reduce new timing costs and extend the
pre-AI baseline. They are an independent test of our trends, not a
replacement for same-hardware measurements or a causal identification
strategy. Where possible, rerun a fixed subset of the public workloads on
our Ryzen desktop using historical Python packages; large-data and
multi-threaded regimes should be separately qualified.
