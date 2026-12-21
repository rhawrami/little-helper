# Dataframe performance pilot: pandas, Polars and DuckDB
**Status (2026-12-20, local): protocol drafted; pilot infrastructure implemented and staged; no new timings taken.** See [implementation and remaining gates](dataframe_pilot_implementation.md) for current status, verified artifacts, commands and outstanding qualification. This is the narrowed Phase 2 pilot. The previous [feasibility experiment](performance_pilot.md) remains intact and is not comparable to this protocol. The rest of this document records the design proposal; implementation does not imply runtime qualification.

## 1. Objective and design choices

We study **changes in the computational efficiency of released Python packages on identical hardware**. pandas, Polars and DuckDB overlap in tabular data cleaning/analytics, so they provide a useful comparison among a mature eager dataframe library, a younger eager/lazy expression engine and an embedded SQL engine. All three are used through their published Python wheels, not Rust or C++ APIs, CLI executables, or custom-built optimized kernels.

This is primarily a **within-project longitudinal** analysis. Cross-project wall-time comparison is informative when we demand the same inputs, output and measurement boundary, but it is not a causal estimate of which architectural decision is better. The implementation and dependencies bundled in Python releases are allowed to improve. A project can improve in one workload and regress in another. Do not interpret a time-series break as proof of AI's contribution; use the existing development activity data as context.

Two important decisions:

* Fix the **logical question and output**, not the sequence of operators. For example, implement a sales report idiomatically in pandas, via Polars' lazy expressions, and via DuckDB SQL. All may use native optimizations, including filter/projection pushdown, operator fusion, parallelism and algorithm selection. An equally constrained eager/step-by-step track is useful as a separate diagnostic, not the main benchmark.
* Force **equivalent materialization**. The main common contract is a fully materialized Arrow table of prescribed logical types, with conversion and canonical casts included. This is not the same as benchmarking only in-engine execution or native frame construction. A DuckDB query that only returns an unevaluated relation is not comparable to a pandas DataFrame, and fetching millions of Python tuples is not comparable to keeping a columnar result.

The added Arrow boundary is a deliberate compromise, not a universal definition of fairness. The native result track should eventually measure the user who wants a pandas DataFrame, a Polars DataFrame or a materialized DuckDB table, rather than an Arrow export. Report those separately; in DuckDB, materializing a new native table can introduce storage work that the other implementations don't have. Also report a scalar-only reduction track with a scalar output, so Arrow creation does not dominate microsecond-level tasks.

## 2. Literature and benchmark precedents

| Source | Implication for our design |
|---|---|
| [H2O.ai Database-like Ops Benchmark](https://h2oai.github.io/db-benchmark/) / [maintained DuckDB revival](https://duckdb.org/2023/04/14/h2oai) | Established cross-engine grouping and joining benchmarks vary key count, data size, key type and group complexity. Report separate task times, not just an overall ranking. Its distinction between first and second runs motivates a stronger explicit cache-state design. |
| [DuckDB: Benchmarking Ourselves over Time (2024)](https://duckdb.org/2024/06/26/benchmarks-over-time) | Direct precedent for historical benchmark curves and memory feasibility. Improvements in parallelism, query execution and ability to process larger datasets are distinct outcome dimensions. We extend the concept to Python entry points and matched time cohorts across projects. |
| [pandas ASV benchmarks](https://pandas.pydata.org/docs/dev/community/benchmarks.html) and [benchmark history](https://pandas-dev.github.io/asv-runner/) | Large inventory of practical operations and memory measurements. Great for selecting diagnostic cases and investigating change points; do not mix published measurements from other machines into our time series. |
| [Polars PDS-H](https://pola.rs/posts/benchmarks/) and [TPC-H](https://www.tpc.org/tpch/) | Multi-table decision-support queries illustrate realistic compositions of projection, selection, join and aggregation. Borrow patterns, not the entire complexity or an assertion of official TPC compliance. |
| [PandasBench (2025)](https://arxiv.org/abs/2506.02345), [project](https://adapt.cs.illinois.edu/projects/PandasBench.html) | Their 102-notebook, 3,721-cell corpus highlights broader API patterns and interactions with other Python code than synthetic SQL-like queries; their portability/correctness failures are instructive for our eligibility manifest. Use the corpus to inform workflow coverage, but do not mistake Kaggle notebooks for the entire enterprise workload distribution. A notebook benchmark is not automatically portable to Polars/DuckDB. |
| [Polars lazy sources and sinks](https://docs.pola.rs/user-guide/lazy/sources_sinks/) and [DuckDB Python result conversion](https://duckdb.org/docs/current/clients/python/conversion) | High-level planning may prune rows/columns and avoid expensive intermediates. Ensure collection/export actually happens; use supported native Arrow APIs, noting that DuckDB versions change their conversion entry points. |
| [Kalibera & Jones, Rigorous Benchmarking in Reasonable Time](https://doi.org/10.1145/2464157.2464160), [effect-size confidence intervals](https://arxiv.org/abs/2007.10899); [Mytkowicz et al., measurement bias](https://sape.inf.usi.ch/publications/asplos09.html) | Independent process repetitions, appropriate variance estimates, randomization, intervals for ratios, and allocating repetitions where variation actually occurs. |
| [pyperf: system tuning](https://pyperf.readthedocs.io/en/stable/system.html) | CPU pinning, NUMA/SMT awareness, stable frequency and monitoring conditions. We borrow its methodology rather than force a microbenchmark-oriented inner loop onto every end-to-end I/O operation. |

These sources support coverage, not empirically estimated workload frequencies. For the expanded core basket, sample documented tutorials, public real notebooks (e.g. PandasBench's documented sample), and analytics SQL examples. Predefine a small coding scheme for data sizes, operators, ordered output, dtypes, data sources, multi-stage flows, and library-specific behavior; tag notebook vs enterprise evidence separately. Publish the sampling frame and counts if using them for weights. Until then equal weight by workload family (not by number of parameter variants) is a transparent provisional convention; no universal speed index in the pilot.

## 3. Complete release-history catalog

### 3.1 Collected records

Sources retrieved 2026-12-20 local (UTC timestamps in the metadata manifest):
- PyPI JSON API: [pandas](https://pypi.org/pypi/pandas/json), [polars](https://pypi.org/pypi/polars/json), [duckdb](https://pypi.org/pypi/duckdb/json), [polars-runtime-32](https://pypi.org/pypi/polars-runtime-32/json); [API specification](https://docs.pypi.org/api/json/). The package-level history contains all currently enumerated versions and surviving distributions, with per-file upload times, yanking flags, Python requirements and hashes.
- Public repository tags from `git ls-remote --tags`: [pandas-dev/pandas](https://github.com/pandas-dev/pandas/tags), [pola-rs/polars](https://github.com/pola-rs/polars/tags), [duckdb/duckdb](https://github.com/duckdb/duckdb/tags), [duckdb/duckdb-python](https://github.com/duckdb/duckdb-python/tags).
- Human readable crosschecks: [pandas release notes](https://pandas.pydata.org/docs/whatsnew/index.html), [Polars Python releases](https://github.com/pola-rs/polars/releases), [DuckDB release calendar](https://duckdb.org/release_calendar).

Actual counts from the captured metadata (including versions currently yanked or with missing files):

| Package | All version records | Final/post version records | Fully yanked final records | Final records with no files | First surviving upload |
|---|---:|---:|---:|---:|---|
| pandas | 122 | 118 | 1 | 0 | 0.1, 2009-12-25 |
| Polars | 435 | 394 | 67 | 1 | 0.0.1, 2021-03-15 |
| DuckDB | 173 | 69 | 0 | 0 | 0.0.2, 2019-05-08 |

730 total rows in `config/benchmarks/dataframe-releases/release_catalog.csv`. Exact versions, first surviving upload timestamps, current yanking reasons, count of candidate Linux/CPython 3.11 wheels and matching source-tag candidates are retained, including non-final versions. 116/118 pandas, 390/394 Polars and 66/69 DuckDB final version records have a candidate matching source tag under the tag rules used. No fabricated commit IDs for unmatched versions. This is a snapshot of what registries expose today, not proof that deleted files/releases were never published. We cannot date a yanking event or recover a deleted file from the current index alone.

Polars has both Rust and Python tags: only Python-prefixed tags are mapped. DuckDB moved its Python client into a [separate repository for 1.4.0](https://duckdb.org/2025/09/16/announcing-duckdb-140); retain both Python and engine tags from then on, and the engine repository before the move. These tag SHAs are source provenance candidates, **not a cryptographic attestation that a wheel was built from precisely that SHA**. Use package provenance where available and record actual embedded engine/binding versions at install time.

Python package versions follow [PEP 440](https://packaging.python.org/en/latest/specifications/version-specifiers/); neither numeric triples nor major/minor boundaries guarantee that a workload is supported/semantically identical. We retain dev/RC releases but exclude them from the main panel. Post-releases are eligible if final and not yanked. DuckDB's `0.0.0` (uploaded in 2023) is specifically treated as a placeholder and not a mainline release. We exclude releases yanked at retrieval from the primary cohort, not assuming they were already yanked at earlier observation dates. Keep them in the inventory and consider a separately justified sensitivity cohort.

### 3.2 Calendar sampling rule

Choose the highest numeric final/post release with a surviving, non-yanked file public **strictly before** each UTC cutoff (not whichever parallel-maintained release happened to be published last). Use PyPI upload, not Git tag creation or upstream announcement date. Separately check that a suitable target wheel and any required package runtime existed by the cutoff. A chosen version with no installable environment is recorded as missing, not silently replaced by a nearby version. A repeated release across cutoffs is one measured cell linked to several dates, not independent progress.

The current census freezes at 2026-12-01T00:00:00Z. The release catalog extends back to first surviving uploads; the proposed first common window starts at year-end 2022 to target CPython 3.11 wheels. The **pilot uses three bolded calendar checkpoints**, while the full annual grid is available for expansion:

| As of (UTC end of day) | pandas | Polars | DuckDB |
|---|---|---|---|
| **2022-12-31** | **1.5.2** | **0.15.9** | **0.6.1** |
| 2023-12-31 | 2.1.4 | 0.20.2 | 0.9.2 |
| **2024-12-31** | **2.2.3** | **1.18.0** | **1.1.3** |
| 2025-12-31 | 2.3.3 | 1.36.1 | 1.4.3 |
| **2026-11-30** | **3.1.2** | **2.2.0** | **2.0.1** |

All 15 cells have a metadata-level CPython 3.11 glibc x86-64 wheel candidate published before the cutoff. Modern Polars splits the Python package and native code into separate wheels; matching `polars-runtime-32` artifacts for 1.36.1 and 2.2.0 were also found before their cutoffs. Exact filenames, SHA-256, dates, URLs, declared Python requirements and repository tag candidates are in `release_grid.json`. These are **not installed/import-verified environments yet**. A wall-clock release date is not a causal treatment date.

Future panel: compare fixed calendar quarters/semiannual points uniformly (avoids overweighting fast release schedules), with first/last patch of each release series or all patches as a secondary event study. Start deep history per-project where tasks and old Python/NumPy builds are supported (pandas before 2022, DuckDB from 2019–20, Polars from 2021). For Python-runtime transitions use overlapping package versions to estimate sensitivity; do not equate a missing package release with zero runtime. Sample additional revisions *after* verifying a shift for diagnosis, not selectively for headline trend estimation.

### 3.3 Python and dependencies

For the first track, fix CPython 3.11.16 (available locally), one base image digest, system libraries, architecture, package wheels and dependencies. Use stock CPython builds, not free-threaded versus GIL builds or native source builds. Prefer official glibc x86-64 wheels, not Musl/alternate SIMD variants; log actual wheel and CPU ISA support. A current CPython patch and modern dependencies with older releases is a controlled contemporary environment, not a recreation of the software stack in 2022.

One universal dependency lock is infeasible over this grid. Actual PyPI requirements show pandas 2.1.4 on Python 3.11 restricts NumPy to below 2, whereas pandas 3.1.2 requires at least 2.0.2. pandas 1.5.2 also predates NumPy 2's ABI change; the [pandas 2.2.2 notes](https://pandas.pydata.org/pandas-docs/version/3.0/whatsnew/v2.2.2.html) identify that release as the first generally compatible with both NumPy 1 and 2. Proposed locks:
- NumPy 1.26.4 for earlier pandas and all Polars/DuckDB candidates; 2.2.6 for pandas 3.1.2. All pin PyArrow 18.1.0 for the standardized output contract. PyArrow 18.1.0 satisfies the newer pandas metadata floor and supports CPython 3.11; actual old/new package interoperability still needs testing.
- Pin pandas dateutil 2.9.0.post0, six 1.17.0, pytz 2025.2 and tzdata 2025.2. These are fixed contemporary supporting dependencies; no timezone workloads in the core. Avoid adding pandas as a dependency to the Polars/DuckDB environments solely for result conversion.
- Bridge: pandas 2.2.3 with both NumPy 1.26.4 and 2.2.6. Same code, task, interpreter, different NumPy cohort, recorded separately. Do not algebraically subtract measured dependency changes from other pandas releases as if interactions did not exist. A proposed separate bridge campaign is two NumPy environments × three sentinel tasks × ten paired blocks (60 observations); not in the static core schedule. Compare overlapping versions and report sensitivity. A historical-ecosystem track pins contemporaneous compatible dependencies, separately answering what a user who installed the release at the time would have experienced.

`wheel-lock-candidates.json` contains 15 date-grid environments plus the extra pandas bridge, with exact wheel URLs/hashes for the target and proposed dependency sets. Published PEP 508 requirements were checked against the CPython 3.11 Linux marker environment; all are metadata candidates, not actual environments. Verify wheel bytes and distribution metadata, the actual interpreter digest and image digest, exact installed package set, ABI/imports and workload semantics before timing. Do not source-build old dependencies as a silent fallback. If a common Arrow version fails, use a narrower common cohort or a separate explicitly pinned output contract; do not change it per project without marking the comparison non-equivalent.

Compute result export as part of the common-output task: pandas `pyarrow.Table.from_pandas(..., preserve_index=False)`, Polars native `to_arrow()` after eager operation or lazy collect, DuckDB version-specific supported native Arrow result conversion. Canonical Arrow output requires schema casts for int widths/string types if necessary; time those casts as part of materialization. This also tests bindings and interop (intentionally), not just underlying engine speed.

## 4. Workloads, abstraction ladder and correctness

The machine-readable contract is `config/benchmarks/dataframe-pilot-protocol.json`. The initial 12 logical workload cases (cache variants count separately) span data ingestion, common analytics and a full workflow. **All three packages** receive each common case, pending native API/correctness gates. No forced compiler/optimizer algorithm.

| Tier | Workload | Why included | Shape and bounds |
|---|---|---|---|
| Primitive / I/O | CSV read (warm/cold) | Tabular ingestion and parsing | Full file, all columns and rows, supplied schema, canonical Arrow output |
| Primitive / I/O | Parquet read (warm/cold) | Standard columnar storage | Full file and schema; frozen layout, codec and rows per group |
| High-level operator | Filter + projection | Everyday selection and column narrowing | Approximately 10% retained, three columns, input row order |
| High-level operator | Filter + derived value + top-N | Ranking, largest orders, reporting | Filter paid, compute revenue integer cents, sort with unique tie-breaker, first 1,000 |
| High-level operator | Low-cardinality group-by | Summary breakdown | 4 string channels, revenue sum and row count |
| High-level operator | High-cardinality group-by | Per-customer analytics | Up to 255k integer keys, same aggregations |
| High-level operator | Dimension join | Fact-to-lookup enrichment | Many-to-one non-null integer keys; unmatched excluded; materialized columns |
| High-level operator | Distinct pairs | Deduplication / population of unique keys | Customer/product keys, no forced keep-first semantics |
| End to end | Sales report (warm/cold) | Typical read-transform-join-aggregate report | Ten Parquet fact shards plus customer CSV; day filter, paid filter, join, revenue calculation, group by day/region/channel, sort final report |

Proposed **native route inventory** (not tested against the historical interpreters; parameter spelling, semantics and Arrow export must be confirmed in tiny correctness fixtures):

| Task | pandas | Polars | DuckDB Python |
|---|---|---|---|
| CSV read | `pd.read_csv(dtype=..., engine="c")` | `pl.read_csv` with version-appropriate schema/dtype arguments, native parser | SQL `read_csv` with explicit column types and delimiter/header |
| Parquet read | `pd.read_parquet(engine="pyarrow")` | `pl.read_parquet` native reader | SQL `read_parquet` |
| Filter/projection | boolean mask + `.loc` | `.filter(...).select(...)` | `SELECT ... WHERE ...` |
| Top-N | vectorized derived column + `sort_values(...).head(...)` or native equivalent | expressions + sort/head (or native top-N if semantics match) | `ORDER BY ... LIMIT ...` |
| Group | `groupby(..., sort=False)` + aggregate sum/size | native `groupby`/ `group_by` and expression aggregations | `GROUP BY`, `SUM`, `COUNT(*)` |
| Join | `merge(..., how="inner", sort=False)` | native `.join(..., how="inner")` | `INNER JOIN` |
| Distinct | project then `drop_duplicates()` | project then `.unique()` | `SELECT DISTINCT` |
| Whole report | projected Parquet reads/concat, filter/derive, merge, group and sort | `scan_parquet`/lazy CSV scan, expressions, join, group, sort, collect | one SQL query over file scans with projection/filter/join/group/order |

Sources for initial route design: [pandas 1.5 I/O docs](https://pandas.pydata.org/pandas-docs/version/1.5/reference/io.html), [Polars group-by upgrade mapping](https://docs.pola.rs/releases/upgrade/0.19/), [DuckDB CSV import](https://duckdb.org/docs/current/guides/file_formats/csv_import) and [Parquet scans](https://duckdb.org/docs/data/parquet). Neither the current docs nor the proposed adapter routes prove exact early-version availability. Prefer the same API shape across version ranges; change only for compatibility or to use a documented native optimization in the task-equivalent track, and label the change.

The final workflow is logically map/filter, join, reduce, sort, not necessarily implemented as manual MapReduce. Allow a library to fuse or skip work. A second explicitly chunked map/reduce workload can test shard-wise partial aggregation and combining partial results, with a frozen strategy common to all capable releases. Label that separately. Reordering allowed where logical semantics permit. DuckDB SQL may require explicit `ORDER BY sequence` for ordered output if an older adapter cannot rely on native order preservation; account for the necessary work inside timing and document it.

### Candidate expansion beyond core

- Basic scalar reduction, arithmetic, wide projection/selective scan, smaller cache-resident tasks, multiple data sizes.
- String cleaning/literal contains, joins including left/anti, duplicate key fanout, skew, nulls, multi-key groups, counts vs count-nonmissing, rolling/window/cumulative operations with explicit partition/order.
- CSV/Parquet writes, serialization and durability (buffered close vs file+directory sync, separate contracts; check decoded data, compression and output size rather than requiring identical Parquet bytes).
- Library-specific: pandas indexing/alignment/MultiIndex reshape; Polars nested list/struct expressions; DuckDB persistent database scan, transaction and indexed lookup. These are valid progress measurements but not added to a balanced cross-library index.
- Polars and DuckDB out-of-core/streaming with fixed memory budgets; standard eager pandas' valid/timeout/OOM status recorded rather than silently substituting user-written distributed/chunked code. Explicit chunking can be its own strategy. Capability from version of first support, independent of speed.
- Add network I/O only as a separate controlled track (§6).

### Data and semantics

Proposed frozen synthetic fixture: 1M rows for qualification and 5M for main pilot, 10 fact columns (numeric IDs, ordinal day, quantity/price cents, status/channel strings, sequence and promo flag), 250k-row customer dimension with region and segment, 10 immutable equal-sized fact shards. Full CSV and Parquet variants contain identical logical data; Parquet Snappy, 100k-row groups written once by the independent generator. Deterministic generator seed, version and test vectors are required; use explicitly specified SplitMix64 and record exact draws, distributions, bytes, file layout and hashes. The generator is not part of any target environment. Precompute and cache references once, not in every measured worker as the earlier prototype did.

At 5M rows, wide data exceed last-level cache; the exact working set depends on widths, compression and representation. Confirm that each in-memory case fits safely in the chosen cgroup before measuring. Future sizes: 100k, 1M, 5M, 20–50M (where memory permits), then separate larger-than-memory track. Avoid a full Cartesian product initially. Include selectivity, cardinality, missingness, sortedness and skew variants selected before timing.

Use a real-data validation workflow as the next extension, e.g. [NYC TLC yellow taxi trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) for a fixed January 2024 Parquet snapshot and taxi-zone CSV lookup (verify actual dataset terms, URLs, schema, retrieval date and content hash before freezing). Filter valid trips, map pickup/dropoff to known zones, aggregate count and revenue for route/day, rank results. Fix canonical preprocessing/rounding/timezone and exact data revision outside the timed operation; keep original input and canonical copies independently hashed. The synthetic sale workflow is not itself evidence about enterprise usage; this real dataset and notebook-derived tasks provide an external check. The real-data snapshot remains an extension; the synthetic fixtures have now been generated and hashed (see implementation notes).

**Correctness gates:** small fixture with known answers (including ties, empty selection, unmatched join rows and duplicates); then full frozen fixture with independent standard-library reference or separately audited oracle. For unordered results compare exact canonical sorted records with multiplicities (not merely a count or sum); use stable Arrow schema, independent streaming/external-sort digest if large, and verify across target releases. Timing excludes correctness checking, independent reference generation, checksumming and output inspection. Avoid holding a massive oracle in worker memory. Keep the input/order contract explicit, ensure exact integer widths and avoid overflow; float/missing/date extension tests need documented tolerances or null semantics. Query result laziness never counts as completion.

Example API changes: [Polars 0.19](https://docs.pola.rs/releases/upgrade/0.19/) changed groupby naming; [0.20](https://docs.pola.rs/releases/upgrade/0.20/) changed default null-key joins. [pandas.merge](https://pandas.pydata.org/docs/reference/api/pandas.merge.html) matches null keys contrary to typical SQL. pandas 3.0 [release notes](https://pandas.pydata.org/docs/whatsnew/v3.0.0.html) also report changed string defaults and Copy-on-Write. Record actual dtype/backend and semantics. In the idiomatic/default-native representation track, a more efficient representation is legitimate; test a pinned object/string representation as a distinct sensitivity if feasible. Explicit logical input schema and result schema remain fixed. No null keys in core to sidestep incompatible join defaults; extend with an explicit no-match or match contract later.

Before timing, build an eligibility table per project/version/workload with adapter revision, exact native API used, feature introduction/removal evidence, correctness status and selected physical dtypes. The currently proposed cases are **candidates**, not proof that all APIs exist in 2022. Polars old/new names and DuckDB Arrow methods need thin adapters; choose by explicit version range rather than try-and-fallback after any error. No Python-loop emulation for missing native functionality. Mark not-yet-supported separately from adapter failures and build failures; add future APIs in feature cohorts. Validate adapters across every selected environment, but do not treat validation latency as benchmark data.

## 5. What is measured

Boundary for resident operations: create and fully load native input outside timer (DuckDB table in memory, pandas/Polars frame); timer starts before native operation/planning and ends after required materialized Arrow result plus schema normalization. No timed Python data generator, no conversion of all input from a different library inside timing, no row-list conversion. Boundary for I/O/workflow: timer starts before opening/reading target data and ends after materialized result; timed reading, parsing, planning, projection, computation and output conversion. Startup/import/connect, host readiness, independent oracle, dataset hash checks and cache reset/verification outside timer. For cold runs avoid schema discovery/mmap of target files in setup; schema is known in manifest. For primary resident cases fresh load does not mean every byte is CPU-cache warm; say resident, not hot CPU cache.

In addition to per-operation latency, retain **total worker elapsed time** as a separate cost (setup/import/cleanup plus validation if in worker). Time-to-first-batch or startup can later be a separate user-oriented track, not silently folded into core results.

| Group | Raw or derived metric | Interpretation / measurement scope |
|---|---|---|
| Latency | Monotonic wall-clock ns (primary) | End-to-end for fixed contract; `perf_counter_ns` inside worker. Publish per-cell median/mean, dispersion, individual observations and interval for paired ratios. |
| Work | Input/output row counts, logical input bytes, file size, rows/s, logical bytes/s | Fix work by workload; track actual rows processed/selected where exposed. Logical bytes are not physical disk I/O; report both. |
| CPU | User + system CPU time, task-clock, CPU-equivalents=(user+system)/wall, occupancy=CPU-equivalents/assigned cores | Per-process/group phase delta, all relevant worker threads; do not use whole-desktop load to claim library utilization. 4 core-seconds / 2 wall seconds = two core-equivalents. |
| Memory | Process lifetime peak RSS, pre-op RSS, phase RSS sampled peak, cgroup peak/anon/file charge, memory events | RSS high-water mark includes load/setup; external sampling can miss fast peaks; cgroup memory includes charged page cache/kernel allocations and is not RSS. Keep scopes distinct. |
| I/O | cgroup block read/write bytes and operation counts; logical input bytes; process I/O counters; spill bytes; output file size | Physical backing-device I/O, logical I/O and data volume differ; one worker per cgroup; cached pages need not cause disk reads. Track temp files before/after and peak via monitoring if supported. |
| Hardware | Retired instructions, cycles, branch misses, cache misses, task-clock, enabled/running time; IPC, instructions/row | CPU counter scope must match measured phase and all worker threads. Counters unavailable are null with reason; multiplexed/scaled counts flagged. Cache events CPU-model-specific; no direct comparison across ISAs as if equivalent work. |
| Noise and environment | Per-core frequency, temperature, load, context switches, CPU migrations, minor/major faults, kernel CPU/memory/I/O pressure, cgroup throttling and OOM | Record before/after; optional sampled telemetry from separate core; not all noisy readings warrant deletion. Define objective invalidity before campaign. |
| Optional | Package energy/estimated joules per task | Only if exposed and calibrated, machine isolated; whole-package power includes unrelated work and is not per-process energy. |
| Outcome | Correctness, eligible/config supported, timeout, OOM/build failure, result counts/size, digests | Missing/failed work is not a zero runtime and may itself indicate capacity progress. |

References: [Linux cgroup v2](https://docs.kernel.org/admin-guide/cgroup-v2.html) defines `cpu.stat`, `memory.peak`, `memory.stat`, `memory.events`, `io.stat` and pressure counters; [perf stat](https://man7.org/linux/man-pages/man1/perf-stat.1.html) documents task-clock and hardware-event measurements. Reset/read phase-scoped counters where supported (memory.peak semantics depend on kernel/interface); otherwise label whole-process/cgroup lifetime explicitly. Record sampled RSS separately from exact kernel high-water mark, don't subtract two lifetime peaks as a phase peak. Run a separate profiler/counter pass if instrumentation perturbs primary wall latency materially; record enabled/running fraction and hardware counter availability. Earlier prototype had no installed perf executable and no hardware counters; do not loosen perf permissions automatically. PMU event definitions/availability depend on CPU and kernel.

For operation-only resident tests avoid counting entire import/loading by externally timing `perf stat -- python ...` and passing those counts off as operation counts. Use a controlled phase signal/attach or dedicated phase worker and verify thread accounting; if only whole-worker profiling is available, publish that as a separate metric. Read-only host snapshots and cgroup baseline/after metrics can accompany every run. File residency verification is not a timed performance metric.

## 6. Execution and cache protocol

### 6.1 Hardware and isolation

Pilot on the existing bare-metal x86-64 Linux Ryzen 7 7700X, 32 GB RAM nominal (verify current inventory, frequency policy, kernel, microcode, RAM speed, filesystem/device). Baseline: one logical CPU with no SMT sibling used by benchmark; four distinct physical cores as a separate secondary case, with per-library thread limits set before import (Polars threads, DuckDB config, BLAS/OpenMP/NumExpr/Arrow pools), record observed thread usage. Any multithreading improvement is valid on multi-core track; single-core track is still useful for algorithm improvements. A one-core affinity alone does not reserve that core from desktop/IRQ activity.

Prefer rootless OCI/Podman **for reproducibility and safety**, not a VM, once validated. Podman is installed on the host; no container was run in this design phase. One fixed base image by immutable digest and exact CPython binary; one per-release layer/venv containing only its pinned wheels. Separate network-enabled acquisition from offline build/run. Verify wheels from the recorded hashes, make a per-env full lock and manifest, run offline with only required read-only input/artifact mounts, disposable scratch, no access to home or project credentials, no network, dropped capabilities, default restrictive security profile and explicit process/memory/time limits. Do not mount a Docker/Podman socket, host devices or the whole repo/home. Dataset stored consistently on the same local SSD bind mount, not container overlay or tmpfs; output/spill on same dedicated scratch filesystem. For Fedora SELinux label only dedicated benchmark directories if necessary, not user home. Run one worker at a time, pin via cpuset not periodic CPU quota if possible, verify actual cgroup CPU/memory/swap controllers. The local pilot uses process affinity instead because rootless cpuset delegation is unavailable; record this policy explicitly and verify live thread masks (see implementation notes). Proposed 12 GiB cgroup memory cap + zero swap and 120 s wall-time worker budget on 32 GiB machine, subject to readiness and qualification. Larger-than-memory track has its own fixed smaller cap or bigger data and storage limits. Track failures and throttling.

Rootless containers share the Linux kernel/page cache with host; starting a new container does **not** magically clear file cache nor reserve compute cores. Cgroups can limit/account resources; their per-cgroup file cache charge may not include pages first faulted by another process/cgroup. Record process/anon and file-charge metrics separately and use a consistent prewarmer. Follow [Podman run options](https://docs.podman.io/en/latest/markdown/podman-run.1.html) and check rootless delegation on this host. If unsupported, don't falsely claim limits; use a user-approved isolated machine/test environment, or report a separate trusted-native-process feasibility track. Compare container vs native using an identical small set of cells after user approval; no mixing of backend results without validation. Venvs alone do not isolate historical code; use existing earlier runner only for its documented feasibility purpose.

Before timed session ask user to close Steam/game processes, browser tabs/other heavy work and pause unrelated repo jobs/cloud sync. No service stoppage or sysctl/BIOS/frequency changes automatically. Choose fixed core IDs avoiding heavy IRQs/used siblings, choose and record stable governor/boost policy (same across campaigns, do not equate Linux governor names with actual frequencies). Check memory available, thermal/disk activity and CPU load for 10 s before each session; a preliminary target is no swap activity, available host RAM >=16 GiB and below 5% busy on selected CPUs/SMT siblings before starting; actual thresholds to approve after reading idle baselines. Track drift, reject/repeat entire impacted blocks with reason rather than selectively excluding slow versions. Use the same image/host config across release cells, avoid OS updates between blocks or start new campaign/environment. Cool-down or fixed preconditioning if necessary, not selective per version. Record governor, boost, thermals, CPU topology, storage device/filesystem and kernel in manifest.

### 6.2 Cache conditions — do not globally drop cache every run

| Condition | Preparation | What it estimates |
|---|---|---|
| Resident input | Fresh worker and native in-memory inputs prepared outside timer; no explicit forced CPU cache flush | Operation on already loaded data, common notebook/analyst usage |
| Warm file | Outside timer, pre-read every target file (including dimension/shards) and confirm >=99% resident pages per file | I/O API/parsing/decoding with file contents cached |
| Cold file | Outside timer, close all handles/mappings, verify immutable clean benchmark file, request eviction for each file only, check <=1% resident pages per file; immediate timed open afterwards | Query/read with Linux data page cache cold, not guaranteed device/controller or directory metadata cold |

Use `posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED)` on **our own dedicated clean fixture files**, outside timer. [Linux manual](https://www.man7.org/linux/man-pages/man2/posix_fadvise.2.html) explicitly makes this advisory; dirty or partial pages may remain. Datasets finalized/flushed once during acquisition; don't use global sync as a routine. File-page residency measured without touching data via `mincore(2)` on appropriate read mapping or supported equivalent ([manual](https://man7.org/linux/man-pages/man2/mincore.2.html)); then unmap, close, and start measurement. Validate the method on fixture files, beware residency permission restrictions/races, other readers/page readahead, and record pre-run resident fraction and physical I/O. If not verified, label cache_state_unverified and do not classify as cold/warm; do not silently proceed. If safe scoped eviction cannot be achieved, postpone cold track or use a dedicated test host, no machine-wide eviction. OS file cache is shared even across separately named containers using same inode. Avoid creating new files per trial to fake coldness (new writes populate cache); avoid O_DIRECT because it would change library's normal read path and many APIs cannot do it. No cold-cache claim from a fresh interpreter alone.

The kernel [drop_caches documentation](https://docs.kernel.org/admin-guide/sysctl/vm.html#drop-caches) cautions about costly global cache eviction. On a personal desktop it would evict unrelated filesystem state and influence subsequent library startup and other services. A truly dedicated server could use a documented test-only global drop as a *different* protocol, never on this workstation without approval. Even then storage firmware/controller cache remains a separate layer. Do not run a same-file workload warmup before a cold observation. For warm file cases preconditioning is explicit and reproducible rather than selecting fastest of repeated calls. Cold vs warm file are separate series, not combined as replicates. On-disk DuckDB database vs direct CSV/Parquet scans are distinct workloads; persistent DB preparation separately measured only when the task includes it. No remote files in first pilot.

### 6.3 Network data: future, not first-pass

Important in actual data engineering, but an internet connection mixes network congestion, DNS/TLS, server load/throttling/caches and package-specific transport with library computation. Start with a controlled separate HTTP range-request/object-storage endpoint on a different host or isolated local service, freeze exact object bytes, server and client protocol, latency/bandwidth policy, request/compression settings, and cold/warm **client + server** cache definition. Network-enabled bench sandbox may connect only to controlled endpoint and contains no production credentials. Report bytes transferred, request counts/ranges, server latency and end-to-end time; analyze local loopback, controlled LAN and remote service separately. Do not pool network timings with local storage/CPU series. Measure native remote readers only where supported (pandas may delegate to PyArrow/fsspec; DuckDB HTTP/S3 and Polars object-store dependencies also evolve); if holding access stack constant is possible, add a separate I/O-control track. Real cloud/S3 data after pilot, fixed region/storage class/service and explicit spend approval.

## 7. Replication plan and analysis

No benchmarking is authorized in the present turn. Static schedule offers three stages:

| Stage | Releases | Logical cases | Scale | Independent complete blocks | Planned observations |
|---|---:|---:|---:|---:|---:|
| Qualification | 6 (earliest/latest per package) | 3 (CSV warm, high group, sales warm) | 1M | 6 | 162 = 108 comparisons + 54 duplicate-anchor observations |
| Core pilot | 9 (three cutoff cohorts) | 12 (includes separate cache cases) | 5M | 10 | 1,170 = 1,080 comparisons + 90 anchors |
| Optional multicore | 9 | 3 (high group, dimension join, sales warm) | 5M | 10 | 270 |

Correctness-only fixtures, install/ABI checks, container/cache/metric preflight first (results not included in timing). The exact workload names and anchor selections are in the protocol JSON. The static planner shuffles workload/cache strata by block and then project/version cells within strata with a pinned seed. Each cell has a fresh process/container/connection; independent observations are *process runs*, not 100 iterations in one Python process. Repeat cache prep before every observation, including duplicate anchors. Use same exact physical dataset for all versions within a block; random data realizations (later robustness) are crossed with versions, not regenerated per release. If file preparation dominates, optimize setup outside measured region without altering cache condition. Store stage, block, time/order, configuration, full environment and raw status for every planned cell; time comparisons pair within case/block; A/B anchor labels point at the exact same installed wheel set, not different builds.

Qualification estimates variability and total worker duration; assess whether the A/A paired median ratio is within +/-5% as an initial practical flag, examine order/drift and confidence intervals. A point estimate near one does not establish equivalence: formal equivalence would require the interval inside a specified tolerance. If the fixture is too fast (e.g. operation below ~0.2 s with poor A/A repeatability), enlarge data or use carefully designed distinct-input batches for a separately labelled microbenchmark without changing output semantics; never report best of N or a hot-result reuse as a typical query. Revisit thresholds using qualification data only; freeze/refingerprint final pilot before inspecting its historical runtime differences. Budget based on qualification actual setup+measurement duration (not current speculation): e.g. hypothetical 5–15 seconds total per observation => ~1.6–4.9 hours for 1,170 observations, 120 s timeout gives a much higher worst case. Split into session blocks with anchors; initial campaign can stop at stage boundary. Timeouts retain partial result/status and build failures/capability are missing with reason, not dropped or imputed. Do not run a job overnight without user authorization.

**Statistics.** Primary effect within each project/task/config is log speedup: `d_b = log(T_old,b) - log(T_new,b)`. Estimate paired mean log speedup and exponentiate (geometric mean paired ratio), report a paired t interval on log ratios if appropriate or block bootstrap for sufficiently many blocks, preserving dependence between versions; publish median absolute latency as a robust descriptive statistic and median absolute deviation/CV, all raw samples, and completed/planned counts. Small n pilot intervals are exploratory, not precise tail latency claims; don't present p99 from 10 observations. For more detailed change analyses use session/block effects and report sensitivity to cache/CPU counts, dependency cohorts and age. Do not call a confidence interval including zero an absence of a speedup. No pooling of 1 vs 4 cores, file cache states, native vs Arrow, different package cohorts or capability-only results. Do not weight a library more because it has more releases.

Use qualification pooled/paired *dispersion* (not the sign of historical changes) to size a separate confirmation. Illustrative initial target: 95% log ratio interval half-width h=log(1.03), ~3%; n≈(1.96*s_d/h)^2 where s_d is SD of paired log ratios, refine with t quantile, minimum 10 independent blocks, maximum 30 before labeling precision-limited. At s_d=0.05, n≈11 before t adjustment; at s_d=0.10, n≈44, implying noise or a larger sample needs addressing. This is a planning approximation, not a guarantee against systematic drift. Set final n ahead of confirmation and use independent blocks; no sequential significance stopping or unilateral removal of slow results. If infrastructure failure is objective, preserve bad block and repeat the whole comparable block with a new ID/reason. Use anchors per project, multiple sessions if necessary. Full annual/quarterly grid only after the instrument is qualified; additional architectures as separate cohorts as agreed.

## 8. Provenance, artifact layout and readiness gates

New artifacts:
- `config/benchmarks/dataframe-releases/release_catalog.csv`: all 730 version rows, not just selected versions.
- `config/benchmarks/dataframe-releases/release_grid.json`: 15 metadata-selected cohort rows; exact wheel and Git tag candidates.
- `config/benchmarks/dataframe-releases/provenance.json`: digest of raw registry/tag source snapshots and generated catalog/grid. The compact wheel-lock candidate manifest has its own source metadata digests.
- `config/benchmarks/dataframe-releases/wheel-lock-candidates.json`: 16 environment candidates (includes dependency bridge). Not a verified environment image/installation.
- `config/benchmarks/dataframe-pilot-protocol.json`: proposed logical case contracts, input shapes, metrics, cache/thread conditions, stages.
- `data/benchmark-local/release-metadata/2026-12-20/`: raw PyPI version histories, selected version/dependency metadata and tag refs. Local ignored data; no remote upload performed.

Metadata-only commands (do not time workloads):

```sh
uv run lh bench dataframe-plan --stage qualification
uv run lh bench dataframe-plan --stage pilot
uv run lh bench dataframe-plan --stage multicore
uv run lh bench dataframe-plan --stage pilot --output /tmp/dataframe-plan.jsonl

# Rebuild snapshots into a NEW output directory from retained raw sources.
uv run lh bench release-catalog \
  --metadata-dir data/benchmark-local/release-metadata/2026-12-20 \
  --output /tmp/dataframe-releases
uv run lh bench wheel-lock-candidates \
  --grid /tmp/dataframe-releases/release_grid.json \
  --metadata-dir data/benchmark-local/release-metadata/2026-12-20 \
  --output /tmp/dataframe-releases/wheel-lock-candidates.json
```

Use development environment with `packaging` installed for lock candidate requirement evaluation. The legacy `lh bench run` command runs the old feasibility suite, **not** the design-only dataframe protocol. The static planner never launches a worker; the new protocol is intentionally incompatible with the old `run` schema. Do not treat a successful plan as successful benchmark execution or validated adapters.

Before pressing start:
1. Approve dataset and output contracts; implement generator and oracle, pin hashes, independent real-data fixture snapshot after source/terms verification. Use separate validation process to avoid contaminating resource boundaries.
2. Download exact wheels in acquisition step (hash verification), lock transitive dependencies plus wheel METADATA verification; build fixed rootless images, inventory interpreter/base digest, version and engine/native runtime, resource caps; no target execution outside isolation. Check install/import and tiny API fixtures for selected releases. Explicit per-version eligibility manifest.
3. Implement all timed cases and result conversion; verify fixture outputs as above. Exact syntax adapters for early Polars/DuckDB and pandas dtype changes. Make Arrow/native paths and timings distinct.
4. Build/read-only host readiness and per-file cache preparation/verifier, cgroup/worker phase counters, quota/timeout/kill and OOM handling, fresh sandbox cleanup. Log actual affinity, threads and resource caps, ensure no secrets mounted. Measure instrumentation overhead separately.
5. Get user approval for machine state and qualification run. Run only qualification first, review A/A variation, actual expense, cache qualification, memory feasibility. Confirm final protocol and pilot sample size before main campaign. Do not run cold cases until cache verification qualifies.
6. Keep immutable campaign manifest with full dataset/adapter/wheel/image/OS/CPU hashes, raw observations JSONL, incomplete statuses, anchor labels, resource scope, raw metric availability, exclusion reasons. Derived tables and eventual object storage integration separate from local timed activity.

This checklist records the original design gates. See the [implementation status](dataframe_pilot_implementation.md) for which are complete. No cloud provisioning, global cache drops, system tuning or new benchmark runs have taken place.
