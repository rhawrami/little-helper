# Phase 2: local performance feasibility pilot

Status: first working harness and exploratory pilot, 2026-12-19 (local date). **Historical feasibility record:** the new [dataframe benchmark design](dataframe_benchmark_design.md) supersedes this suite for the next pilot; the old timings and commands below are retained for reproducibility, not a comparable research series. See [research design](performance_research_plan.md) and [hardware notes](performance_hardware.md). This is a development/measurement-validation campaign, not a historical performance index or evidence of AI impact. We have not yet frozen the research workload basket or the release calendar.

## What's implemented

The independent `lh bench` command runs a pinned JSON workload specification against explicit project/version/Python environments. It does not change repository collection, census config, or the object store. No services are stopped, system settings changed, or cloud resources ordered.

- `doctor`: read-only host snapshot (CPU topology, affinity, flags, kernel, governors, memory/swap, load, perf permissions setting, sampled CPU utilization).
- `prepare-cached`: offline feasibility preparation from the *existing trusted unpacked uv wheel cache*; copies selected artifacts into fresh per-release venvs without modifying that cache. No internet required. The uv cache layout is implementation-specific; this convenience command is not the long-term historical build system.
- `run`: randomized complete blocks, single worker at a time, a new interpreter process for every observation, one warm-up by default; worker affinity and library thread limits are set before library import. Absolute interpreter paths, expected release versions and case IDs are explicit. Independent Python references check correctness and canonical input and output digests must agree across all valid observations of a case. The timed call, not data generation, warm-up, validation, interpreter startup or serialization of results, is measured.
- `summary`: per-cell count, valid count, median wall time and coefficient of variation (sample standard deviation / mean). Raw status and timing observations are retained. Missing or failed workers do not become zero runtimes.

Each campaign gets a new run ID under `LH_DATA_DIR/raw/performance/` (or explicit `--output-dir`), a manifest with suite, schedule, script/manifest hashes, environment listings and host snapshot, append-only `runs.jsonl` with host readings, input/output digests, per-process CPU-time, page faults, and full worker diagnostics, and a final `summary.json` with raw results hash. Peak RSS is the process **lifetime** high-water mark, not a timed kernel-only memory measure. Hardware counters are currently null; the `perf` executable is not installed on this machine. Environments are fingerprinted using Python binary and distribution RECORD digests, not an original wheel archive hash or a full build attestation. There is no automatic remote upload.

The feasibility worker uses trusted cached binary wheels and sanitized worker environments, not a secure container sandbox. It does not block an untrusted program from accessing the filesystem or network and does not enforce cgroup RAM budgets. Before arbitrary historical source builds or untrusted releases, implement rootless, network-restricted execution with only necessary read-only mounts, no credentials, bounded memory/CPU/time, and verified archived wheel/source artifacts. The offline helper is not a general dependency resolver.

## Pilot workload inventory

The selected cached release pairs and interpreters are defined in `config/benchmarks/pilot-environments.json`. These are convenience selections based on local artifact availability, not randomly chosen historical release cohorts; no verified release dates or freeze eligibility are asserted.

| Project | Releases measured | Same Python within project | Tasks |
|---|---|---|---|
| NumPy | 1.26.4, 2.2.6 | 3.10 | Boolean filter/reduction over 250K and 1M elements; dense FP64 matrix product at 256 and 768 dimensions |
| Polars | 2.0.0, 2.1.0 | 3.11 | Filter + ordered group sum/count, 250K rows / 1K possible keys and 1M rows / 100K possible keys; filter + ordered top-1000 over 1M rows |
| DuckDB | 1.5.6, 2.0.0 | 3.14 | Same logical group and top-N workloads as Polars, using SQL over an in-memory table |

`config/benchmarks/pilot.json` fixes the seed, dataset dimensions, group cardinalities, and native tasks. Data are generated with a stdlib PRNG rather than any target library, and input hashes cover the generated integer columns; matrix inputs use exact binary rationals derived from integer draws. Grouping and top-N output are exactly validated, with ordering and tie-breaks explicit. Matrix products are checked against independently calculated sample entries and every row sum, and all output hashes must match across releases. This is not a proof of correctness for every possible matrix. The DataFrame/SQL operations are deliberately high-level; planner/implementation changes are allowed. DuckDB's timing includes fetching Python rows, whereas Polars ends on a materialized native DataFrame. **Do not compare absolute timing across projects** until output boundaries are standardized. Within-project comparisons are the intended use.

The ratio of runtime to setup is especially small for this suite. Load/prepare data and calculate the independent reference before timing, but the current implementation repeats that work in every worker and regenerates a temporary CSV before each DuckDB test. Cache frozen datasets/references in a future version to make larger matrices affordable and do not accidentally measure setup.

Pandas adapter is available for the two dataframe tasks, but not included in or validated by the measured release grid. scikit-learn, SciPy and PostgreSQL are still planned; cached scikit-learn packages and PostgreSQL binaries were not present. DuckDB supplies an initial SQL workload without managing a system service. These choices do not replace the agreed project selection criteria.

## Local commands

From the repo, after `uv sync`, inspect readiness:

```sh
uv run lh bench doctor --threads 1
uv run lh bench doctor --threads 4
```

For this specific host, using the cached releases and already installed interpreters:

```sh
uv run lh bench prepare-cached \
  --output data/benchmark-local/prepared-v1 \
  --python "3.10=$HOME/.local/share/uv/python/cpython-3.10-linux-x86_64-gnu/bin/python" \
  --python "3.11=$HOME/.local/share/uv/python/cpython-3.11-linux-x86_64-gnu/bin/python" \
  --python 3.14=/usr/bin/python3 \
  --anchor numpy-1.26.4
```

The output directory must be new; it has already been prepared on the original desktop. For another machine, install suitable interpreters and pinned trusted wheels in separate venvs (record wheel hashes and dependency locks), then supply a JSON environment manifest with an absolute or manifest-relative interpreter path per version. An example is available at `config/benchmarks/environments.example.json`. A/A uses two environment IDs pointing at the same installed version and interpreter.

```sh
# Show the complete randomized schedule before spending compute time.
uv run lh bench run --environments data/benchmark-local/prepared-v1/environments.json --blocks 3 --dry-run

# Run after arranging an idle machine (development pilot may run interactively).
uv run lh bench run --environments data/benchmark-local/prepared-v1/environments.json --blocks 3 --threads 1

# Select just one project; use a different CPU core or count as a separate campaign.
uv run lh bench run --environments data/benchmark-local/prepared-v1/environments.json --project numpy --blocks 5 --threads 1 --cpus 2
uv run lh bench summary data/raw/performance/<run-id>
```

By default physical-core representatives (one allowed logical CPU per detected core) are selected; explicitly setting `--cpus` chooses specific logical CPUs, including SMT siblings if desired. Pinning our process does not reserve that core from other processes. Monitor readiness and availability of the same CPU and its SMT sibling; do not stop services or change the governor automatically.

## First exploratory measurements

All measurements were made on the existing Linux Ryzen 7 7700X machine, with one logical CPU (CPU 0), library thread limits of one, warm in-memory tasks and the existing `powersave` governor. It was an ordinary interactive desktop session; no operating-system tuning or workload shutdown was attempted.

Two campaigns were run, both on 2026-12-19 local time (UTC Dec 20):
- Smoke test `20261220T043223Z-459e823d12`: 20/20 valid cells (one replicate).
- Repeated/A-A pilot `20261220T043301Z-003657ee72`: 72/72 valid observations across 10 cases, 6 distinct releases, 3 blocks, and an additional duplicate NumPy 1.26.4 environment label (four tasks × three runs). All input/output checksum pairs agreed within each case. Total elapsed 40.6 s; combined timed calls ~0.90 s, showing that measurement setup dominated this initial workload matrix. The original run's manifest pins its exact runner/worker hashes. The raw files are retained locally.

Representative medians, milliseconds, from the repeated campaign. Values are exploratory, not claims of improvement.

| Workload | Earlier release | Later release |
|---|---:|---:|
| NumPy filter + reduce, 1M | 3.584 | 3.683 |
| NumPy matmul, 768×768 | 11.842 | 12.277 |
| Polars filter + group, 1M / 100K keys | 16.168 | 18.186 |
| Polars filter + top-N, 1M | 43.588 | 44.758 |
| DuckDB filter + group, 1M / 100K keys | 55.945 | 52.972 |
| DuckDB filter + top-N, 1M | 5.598 | 4.820 |

A/A (same NumPy 1.26.4 interpreter, separate labels):

| Workload | Label A median ms | Label B median ms |
|---|---:|---:|
| Filter + reduce, 250K | 0.939 | 0.914 |
| Filter + reduce, 1M | 3.584 | 3.689 |
| Matmul, 256 | 0.461 | 0.521 |
| Matmul, 768 | 11.842 | 12.052 |

The two labels differ by about 13% on the smallest matmul; across all cells the largest within-cell CV was 29.6% (one small DuckDB aggregation). Three independent repetitions are useful for debugging, not sufficient for robust inference. We should improve repeatability with an idle readiness checklist, periodic anchors, larger task sizes or well-defined repeated calls (avoiding artificial reuse of results), and enough interleaved independent blocks to target measurement precision. Do not hand-pick good-looking cases or drop noisy measurements after observing the direction of relative gains.

## Next steps before a research-grade pilot

1. Finalize workload families, semantics and inclusion/availability (including feature introduction/removal), and choose a historical release grid independently of timing. Match census freeze and record release tags/SHAs/dates. Expand coverage in the proposed domains, beginning with NumPy, pandas, scikit-learn, and PostgreSQL, where histories are long.
2. Add general locked historical build recipes/artifact hashes, container execution for historical code (unprivileged, network disabled for runs, separate build stage), exact version/dependency controls and explicit build failure statuses. Runtime/dependency comparisons should be distinguished from source-only comparisons; NumPy binary wheels may contain different BLAS builds.
3. Make readiness and qualification formal: idle desktop, stable governor/thermal/memory settings chosen with the user, CPU-affinity/SMT checks, per-run CPU/thermal/pressure snapshots and A/A repetitions across time blocks. Add perf counters when accessible without weakening system security; network/IO and external DB server metrics need separate timing boundaries. Extend to fixed 4/8-core tracks.
4. Construct reusable datasets and references including real datasets and larger workload sizes; hash both input and output and validate independently. Track exact memory budgets, cold/warm conditions, and time-to-quality for training. Summary should eventually model paired block effects, uncertainty and coverage; no aggregate trend from this convenience sample.
5. Export canonical/rebuildable tables and approved manifest/raw data to the existing data store; integrate joins with census project IDs. This implementation writes local JSONL and summary only. Keep hardware purchasing as a later decision justified by local pilot.
