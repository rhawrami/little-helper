# Longitudinal software performance: research design

Status: proposed design, 2026-12-18; feasibility harness and initial exploratory local timings completed 2026-12-19 (see [local performance pilot](performance_pilot.md)). This is not a preregistered analysis or a frozen historical benchmark panel. The collection and sample-selection work remains unchanged.

**2026-12-20 update:** the next pilot is narrowed to pandas, Polars and DuckDB through their Python packages. See [dataframe pilot protocol](dataframe_benchmark_design.md) for collected release catalogs, proposed dependency locks, workload/cache contracts and static schedule. No timed runs under this protocol have been performed. The other project candidates below are for future expansion.

## 1. Question and scope

Measure how efficiently important open-source software accomplishes the same useful work over its history, conditional on a specified hardware environment. The motivation is to understand software progress during the rise of AI coding assistance, from autocomplete to agents that implement, test and optimize code. Repository activity (commits, reviews, lines changed, releases) is an intermediate output; faster or more resource-efficient released software is a tangible outcome for users.

The primary contribution is a descriptive, reproducible longitudinal performance panel, and an examination of whether the pace, composition and distribution of progress have changed in the AI era. We do not require a causal estimate of how much progress AI produced. A change in trajectory is consistent with changing development tools and practices but does not establish even the sign of AI's causal effect; other simultaneous changes can produce the same pattern. The existing little-helper git/review/policy/AI-marker data can contextualize observed changes. Visible AI markers are incomplete lower-bound signals, not verified adoption dates.

Questions:
- How quickly do projects improve on stable, representative tasks? How often do they regress?
- Does the distribution of performance gains or the frequency of large improvements change across periods?
- Do improvements show up in latency, throughput, CPU work, memory, or other resources?
- Are improvements broad across tasks, or concentrated in particular configurations and hardware?
- Does functionality expand (including newly feasible data sizes) even when existing tasks do not accelerate?

The proposal is to start with data processing and scientific computing because their outputs are verifiable, workloads are easy to specify, and existing benchmarking infrastructure is mature; extend to other easy-to-test domains after validating the instrument.

## 2. Prior research and infrastructure

The general AI/OSS literature is covered by [literature_review.md](literature_review.md). The following specifically inform this phase:

| Work | Relevance |
|---|---|
| Kaltenecker et al. (2023), [Performance evolution of configurable software systems](https://doi.org/10.1007/s10664-023-10338-3) | 190 releases across 12 configurable systems; 75% of changes affected fewer than half of the configurations studied; test more than defaults and multiple workload configurations. |
| Mühlbauer, Apel & Siegmund (2019), [Accurate Modeling of Performance Histories for Evolving Software Systems](https://www.se.cs.uni-saarland.de/publications/docs/MAS%2B19.pdf) | Adaptive revision sampling; start from releases, then investigate change points with finer-grained measurements. |
| Sherry & Thompson (2021), [How Fast Do Algorithms Improve?](https://ieeexplore.ieee.org/document/9540991) | Historical algorithm families; heterogeneous and often discontinuous progress. Theoretical complexity is different from measured runtime. |
| Vondra (2024), [PostgreSQL OLTP](https://vondra.me/posts/postgres-performance-archaeology-oltp/) and [OLAP](https://vondra.me/posts/postgres-performance-archaeology-olap/) performance archaeology | Historical PostgreSQL tests on fixed hardware, with scripts and raw query timings. Distinguish warm/cold runs, planner regressions, parallelism, and workload types. |
| [DuckDB's retrospective](https://duckdb.org/2024/06/26/benchmarks-over-time) (2024) | Longitudinal H2O.ai-style group-by/join, import/export and window workloads on one machine, with changes in memory feasibility. |
| Virtanen et al. (2020), [SciPy 1.0](https://doi.org/10.1038/s41592-019-0686-2) | A nine-year historical benchmark of nearest-neighbor search; precedent for using Airspeed Velocity with past library releases. |
| Kalibera & Jones (2013), [Rigorous Benchmarking in Reasonable Time](https://doi.org/10.1145/2464157.2464160); Mytkowicz et al. (2009), [Producing Wrong Data Without Doing Anything Obviously Wrong](https://sape.inf.usi.ch/publications/asplos09.html) | Replication at appropriate levels, uncertainty estimates, and experimental randomization to reduce measurement bias. |
| Erhabor et al. (2025), [Measuring the Runtime Performance of C++ Code Written by Humans using GitHub Copilot](https://doi.org/10.1109/ICSE55347.2025.00059) | AI assistance need not improve the runtime of the resulting software; early C++ experiment, not a general finding about current agents. |
| [GSO](https://arxiv.org/abs/2505.23671), [SWE-Perf](https://arxiv.org/abs/2507.12415), [SWE-fficiency](https://arxiv.org/abs/2511.06090), [SWE-Pro](https://arxiv.org/abs/2606.25530) | Existing repository-level performance-optimization tasks, validation pipelines and historical expert patches. Potential diagnostic data; these are capability tests, not representative longitudinal performance indices. |
| Demirer, Musolff & Yang (2026), [Writing Code vs. Shipping Code](https://www.nber.org/papers/w35275) | Coding activity gains need not translate to releases or useful outputs; motivates measuring the behavior of released software. |

Reuse or adapt the following, pinning the benchmark implementation and generator independently of the project's release:
- [Airspeed Velocity (ASV)](https://github.com/airspeed-velocity/asv); existing suites for [NumPy](https://numpy.org/devdocs/benchmarking.html), [SciPy](https://docs.scipy.org/doc/scipy/dev/contributor/benchmarking.html), [pandas](https://pandas.pydata.org/docs/dev/community/benchmarks.html), and [scikit-learn](https://scikit-learn.org/stable/developers/contributing.html). Historical published timings help with validation/discovery but are not automatically a controlled common-hardware panel.
- [H2O.ai / DuckDB database-like operations](https://github.com/duckdblabs/db-benchmark): group-by and join with varying cardinality, type, data size and missingness.
- [TPC-H](https://www.tpc.org/tpch/) query patterns and pgbench for databases; do not let a complex synthetic suite substitute for common queries, or describe a partial workload as a certified TPC result.
- [MLPerf Training](https://mlcommons.org/benchmarks/training/): time to a predefined quality target rather than merely time until training stops.

This is a targeted literature review, not proof of novelty. We have not identified an existing study that combines a standardized long-history panel of released OSS computation with an examination of AI-era progress.

## 3. Projects and sampling

Use the existing significance criteria in [sample_selection.md](sample_selection.md). The benchmark subset can extend the existing project census if needed; proposed projects not yet in the census must be independently verified against the same inclusion rules, not silently added to it. Avoid selecting projects on their observed speed gains. Include mature and younger projects, but stratify by age and maturity.

Proposed seven-project starting set (not final inclusion decisions):

| Domain | Candidate projects | Representative tasks |
|---|---|---|
| DataFrame processing | pandas, Polars | Filter, group-by/aggregate, sort, join, deduplicate, read/write, composed analytical pipeline |
| Numerical/scientific | NumPy, SciPy | reductions, arrays and broadcasting, matrix operations, sparse computations, interpolation, nearest-neighbor search, optimization |
| Statistical learning | scikit-learn | OLS, ridge/lasso/elastic net, logistic regression, SVM, KNN (fit and predict), trees/ensembles, K-means, PCA, preprocessing, CV |
| Databases | PostgreSQL, DuckDB | scan/filter/sort/limit, indexed lookup, grouping, joins, import/export, representative read/write transactions and analytical queries |

Next candidates: data.table, XGBoost, LightGBM, SQLite, ClickHouse, Arrow/PyArrow, Zstandard, OpenCV, Pillow, FFmpeg. Languages, compilers and operating systems can follow. Avoid pooling disparate maturity cohorts without explicit weights. Young projects enter once they have a qualifying release and should not backfill nonexistent history. Treat package/binding relationships (e.g. Arrow and PyArrow) and dependencies (e.g. scikit-learn / SciPy / NumPy / BLAS) as such, not independent observations.

For calendar trajectories, initially sample the latest stable release in each release line that was available at a fixed observation date (annual for an inexpensive feasibility pilot; quarterly or semiannual on expansion). Record the exact tagged version, commit SHA and public release timestamp; define stable releases consistently, exclude prereleases from the primary panel, and map old untouched quarters to the same previously measured artifact rather than rerunning/counting it as new independent evidence. Where a project maintains multiple lines, choose a predeclared mainline rule; do not silently select by results. For phase 2's first alignment with the census use the freeze from config/study.yaml (currently events before 2026-12-01 UTC). Future snapshots may extend the freeze explicitly.

Illustrative descriptive eras: a longer pre-AI baseline (2015–2019), transition (2020–2022), widespread LLM assistance (2023–2024), agent era (2025 onward). These are not treatment dates. Preserve exact release dates and use sensitivity analyses with alternate breakpoints. Later use commit bisecting or adaptive sampling to localize large shifts, without retroactively changing the predetermined release grid.

## 4. Benchmark the computational objective, not the implementation

Primary tests should reflect work that users actually perform. A stable, higher-level operation allows software to improve the complete call path: query planning, execution, indexing, memory, lazy evaluation, operator fusion, algorithms, vectorization, parallelism, and even skipping work entirely.

Example: benchmark a filter/sort/limit query over a fixed transactions dataset with the same logical schema, declared indexes and expected result, letting PostgreSQL select its plan. Do not force an index scan merely to make versions use the same implementation. Capture EXPLAIN plans separately to diagnose why improvement occurred. Forced scans, SIMD kernels and individual solver iterations have value as secondary diagnostics, not as the primary outcome.

Three tiers:
1. Primitive operations for diagnosis (e.g. reduction, scan, solver iteration).
2. Common high-level tasks for the core panel (e.g. grouping, joining, model fit, query).
3. End-to-end workflows (e.g. load Parquet -> filter -> join -> aggregate; preprocess -> fit -> predict), including materialization/serialization when specified.

Ground the core suite in ordinary use: survey documented tutorials, public notebooks, examples, and established workload suites; predefine workload coverage by domain. If we sample public code to estimate frequency, publish the sampling frame and its limitations (public notebooks are not necessarily enterprise usage). Do not give a rare obscure operation more weight merely because it is easy to benchmark or produces a large speedup. Publish operation and workflow results separately; no requirement to estimate precise real-world usage weights before the pilot.

Use fixed public/synthetic datasets with recorded seeds and hashes, plus selected real-world datasets where licensing permits. Select representative sizes and distributions rather than a full Cartesian product:
- Data volumes that fit in cache, fit in RAM, or exceed RAM (out-of-core where supported).
- Low/high grouping cardinality, integer/string keys, nulls, duplicates, skew, sorted/unsorted inputs.
- Dense/sparse feature matrices, different observations/features, dtype, regularization, random seeds.
- Common storage layouts, cold/warm cache, and predictable output sizes.

Example analytical SQL (add a deterministic tie-breaker for equivalent top-N results):

```sql
SELECT id, amount, created_at
FROM transactions
WHERE amount > 100
ORDER BY created_at DESC, id ASC
LIMIT 1000;
```

The schema, data, eligible indexes, configuration, materialization boundary and output contract stay constant; the optimizer remains free. Measure planning+execution as appropriate and optionally separate pure execution. Distinguish server-only timing and client-facing elapsed time.

For ML, define the model/objective, preprocessing, regularization, convergence tolerance, quality checks and seed policy. Measure fit and prediction separately, and time to comparable solution quality; a faster iteration count or a less accurate answer is not equivalent progress. Keep a fixed algorithm track for diagnoses and a task-equivalent track where algorithm choice is genuinely free. Verify feature labels, row ordering where relevant, float tolerances, missing-value semantics, and numerical correctness before admitting runtime observations. For lazy libraries force the required result to materialize; no measuring only construction of a lazy plan.

## 5. API evolution, feature availability, and what is comparable

The invariant is the **computational task**, not an API name or source snippet. Define each workload as a versioned spec with reference inputs, output contract and timing boundaries. Use thin version-range adapters to call native equivalents when names/signatures change; test adapter correctness and keep adaptation/preparation overhead outside a timed operation unless it is part of the defined workflow. Do not emulate a missing feature with our own implementation, nor use future optimized APIs retroactively. A changed default that alters the actual task (e.g. a solver stopping criterion, null semantics) must be normalized for the controlled track.

Maintain three panels:
- **Fixed core**: tasks native and semantically comparable over a predeclared project-specific historical window. Compare like with like. Report the narrower scope and likely selection toward mature tasks.
- **Supplementary cohorts**: tasks added after the common baseline, tracked from first supported release (or common compatible window). Record introduction and removal dates; do not impute earlier runtime, treat as zero, or use infinity in the index. Compare within cohorts and use explicit denominators when the basket changes.
- **Capability/feasibility**: availability of features, completion of workloads within a fixed time/memory budget, and maximum feasible problem size. Report separately from speed. A successful new feature or a formerly impossible out-of-core workload is progress even if it has no old timing comparator.

Missing states must be distinct: not yet supported; removed; unsupported on a particular architecture; incompatible dependency/build; timeout; OOM; incorrect output; benchmark infrastructure failure; valid. Do not silently drop any. Preserve the reason, logs and attempted version. Report the share of planned observations completed by time, project, task and machine; build failures can select away old/complex software.

Freeze core workload IDs, parameters, expected outputs and initial aggregation weights before inspecting historical performance, with protocol changes versioned. Overlapping tasks that cannot remain comparable all the way through are reported in a shorter common window rather than arbitrarily declared identical.

## 6. Hardware and configuration

Hardware is a measured interaction, not merely a nuisance. Older software cannot exploit newer SIMD/ISA, parallelism or accelerator functionality that did not exist in its era; modern software using those capabilities more effectively on a fixed modern machine is a real conditional software gain, but not the same estimand as gains on older hardware.

Proposed progression:
- One fixed bare-metal contemporary x86-64 Linux machine for feasibility and the primary initial series (the available Ryzen desktop is a candidate).
- Replicate a strategically selected subset on an older x86-64 CPU with a broadly supported ISA baseline, a newer ARM64 server (record actual SVE/SME/NEON availability rather than assuming it from architecture), and optionally a many-core enterprise server.
- Added 2026-12-23: the owner's MacBook Air M4 is the first ARM64 cohort, running natively on macOS ([plan](macbook_benchmarks.md)). It adds current consumer hardware but does not replace an ARM64 server.
- Benchmark the *same* release/task combinations on each machine, compare within hardware first, and report between-machine interactions separately. Hardware changes create new series. To renew a machine, overlap a frozen bridge panel on old and new; preserve originals, never splice timings unannounced.

For fixed workload w, version v and hardware h, define relative speed S(v,w,h) = T(baseline,w,h) / T(v,w,h). A hardware interaction between old and new hardware is S(v,w,new) / S(v,w,old). A fixed modern machine measures modernization inclusive of newfound hardware utilization; a historical or ISA-restricted track shows what improvements translate to older resources. ISA restriction where feasible is diagnostic, not a perfect substitute for old hardware (caches, bandwidth, microarchitecture differ).

Pin resources explicitly:
- Physical CPU model/stepping, cores/SMT, CPU affinity/NUMA, exposed ISA, governor/turbo policy, memory size/channel/speed, storage/filesystem, host kernel/microcode/firmware, OS image.
- Thread limits and memory budget; record actual CPU time/threads, not just wall time. Run single-thread and fixed N-core tracks where supported (plus optional default/full-resource track). Higher parallelism can reduce latency while raising total CPU work.
- Cold/warm cache semantics; database storage and client placement; deterministic resource limits; no noisy concurrent test/build/collector on the measurement host.
- Dedicated hardware is preferable; a VM with dedicated vCPUs is suitable for feasibility and possibly a separately validated panel, not equivalent to exclusive bare metal. Cloud instances can change hosts and CPU models; record host characteristics per run, use anchor workloads, separate changed environments and reject unstable trials per predefined criteria.

Two environment regimes:
- **Controlled:** change target project version with common compatible compiler/runtime/dependencies/build flags and resource settings. Helps isolate release changes. If no single common environment exists, use overlapping compatible windows or mark unavailable; never pretend pinned dependencies are identical when they aren't.
- **Period-correct ecosystem:** use archived compatible dependency/toolchain versions (exact locks, artifact hashes and container images) representing a documented historical release environment, run on the same hardware. Captures ecosystem gains, including compiler and dependency progress, but cannot attribute these to target project alone.
- Optionally compare a standardized user-default track (with default changes recorded) versus a harmonized configuration track. Release defaults may themselves be valuable improvements.

## 7. Measurement protocol and data model

Collect raw repeated observations, not merely the best run. Primary outcome: validated task wall-clock seconds, expressed as latency or throughput where appropriate. Secondary: user+system CPU time, retired instructions, cycles, peak RSS, I/O/faults, cache/branch events and energy where available and valid; record unsupported counter events as missing rather than zero. CPU counters are not universally available on VMs and are not directly comparable across microarchitectures. Define measurement boundary (e.g. process tree/children or DB server, not just the client) and units. Separate instrumentation runs if counters/profiling perturb timing. Record build time independently; it is not part of runtime except when definition includes setup/JIT.

Use a clean setup, idle dedicated worker, fixed affinity, documented warm-up/cache policy, and randomized/interleaved release order within matched blocks. Separate compilation/download from timed execution. Repeat across independent processes and, on a subset, builds and time blocks; choose replication counts by pilot variance/error target, not by finding significance. Estimate paired/log-ratio uncertainty at an appropriate block level; time points, dependent workloads and repeated runs are not independent. Report central estimates and dispersion, not only best-of-run. Preserve raw timings including failed/outlier runs and documented exclusions. Validate repeatability with same-version A/A tests and frozen reference workloads run periodically to detect platform drift. Prevent performance results from encouraging benchmark-specific output shortcuts by checking results against independent references.

Proposed tables (Parquet under LH_DATA_DIR; committed small manifests in the existing project style):
- projects / versions: project ID, source URL, tag/SHA, release time, date freeze, source archive/hash.
- workload_specs: versioned ID, operation/family, parameters/config, dataset hashes/seeds, semantics and expected outputs, eligibility intervals, adapter version/hash.
- machines / environments: machine ID, hardware and software fingerprints, container/lock/toolchain hashes, compiler flags, dependency versions, resource settings.
- builds: version/environment, resolved artifacts, build commands/log hashes, status and duration.
- runs: run ID, exact identifiers above, block/order/replicate, timestamps, cache state, measurement boundaries, status, correctness result, per-run resource metrics, exclusion reason and raw log reference.
- derived: per-cell estimates and intervals, change points, standardized indices, coverage and failure counts.

Make all raw results and environment specifications immutable, hash artifacts, retain failed-build diagnostics, and push in batches to the existing Spaces-backed data store. Keep benchmark downloads/builds/cache on local scratch/NVMe and do not perform uploads during timing. Do not modify the existing census or collection behavior; add independent benchmark code/config and join by canonical project IDs and SHA/timestamps when needed. Archive source/build recipes as permitted (the collector's rolling mode intentionally deletes clones). Treat historical code as untrusted: build/run in network-restricted, unprivileged isolated environments without project secrets and under time/resource limits.

## 8. Analysis and weighting

Report absolute runtimes, relative speedups, coverage, configuration distributions, regression frequencies and feasible scale. Let y = -log(T) for comparable cells; differences are log speed ratios; log changes can be aggregated without giving the slowest benchmark all the weight. A 2x speedup and 2x slowdown cancel in an equally weighted geometric mean of ratios. Avoid treating unavailable tasks as timed values.

Use a fixed hierarchical basket: configuration weights within workload, workload weights within project, project weights within domain, domain weights overall. Publish these weights in advance; equal weights within each hierarchy are a defensible pilot default, with workload-frequency weighting as sensitivity if representative evidence exists. Also publish per-project and per-domain results; do not weight a project more just because it has more cases, releases or contributors. For each aggregate, report balanced comparability and coverage; changing cohorts must not mechanically shift the headline index. Explicitly label any chain-linked/supplementary series, as well as estimates conditional on surviving projects/buildable versions.

Describe distributions and trajectories, annualized changes on matched intervals, and date/project-age heterogeneity. Compare multiple calendar-era cuts descriptively with uncertainty and sensitivity to influential projects and large shifts. Retain the signs and sizes of regressions as well as improvements. Account for dependence among projects sharing upstream libraries; repeated timings improve measurement precision, not the number of independent projects. Connect large validated performance shifts to relevant commits/releases, their upstream dependency changes, release notes and existing little-helper activity/AI-marker metrics. An observable AI marker is not proof of how an optimization was written, and a calendar break alone does not establish causality. Do not infer AI's contribution from the shape of a trend or label it an attributable productivity gain.

## 9. Implementation sequence and open decisions

1. Freeze an initial project/workload inventory and inclusion rules. Start with a small feasibility subset spanning three domains (pandas/Polars or equivalent, scikit-learn, PostgreSQL), two or three historical releases plus recent release per project; expand to all seven if builds/measurement work.
2. Implement workload specs, version eligibility, adapters, correctness tests and a run manifest format. Reuse ASV/H2O/TPC-style work when suitable; avoid a hard dependency on any changing upstream benchmark suite.
3. Build isolated environments and establish a reproducible baseline on one host. Test A/A variation and drift anchors, warm/cold and thread-count policies, time/resource budgets.
4. Time a representative matrix; measure build/cache/storage cost and runtime variance. Refine workload sizes, replication and machine selection based on feasibility and documented protocol, not observed direction of performance change.
5. Run the frozen core release grid through the census cutoff; add capability and later-feature cohorts. Publish raw results, per-project charts, confidence/coverage and build logs.
6. Validate a subset on a second fixed hardware cohort (older x86 or ARM64, depending on research value and cost). Investigate selected change points using commits and existing census data.
7. Expand domains and repeat at future freezes.

Open choices: actual pinned time window per project; representation of release lines; benchmark coverage and realistic usage evidence; how large the out-of-core track should be; exact hardware and spend cap; tolerable measurement variance; build-environment coverage; index weights; which historical ecosystem images are reproducible; whether to build a benchmark dashboard.

The [MacBook Air M4 cohort](macbook_benchmarks.md) is planned but not built; no other machines have been provisioned. The exploratory local measurements are documented in [performance_pilot.md](performance_pilot.md); they validate feasibility, not the research hypotheses.
