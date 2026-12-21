# Dataframe performance qualification: first timing results

**2026-12-21 — exploratory measurement qualification, not the historical study.**
Source: `data/benchmark-local/dataframe-v1/qualification-run-01/`, with derived `analysis-summary.json`. The raw observation file SHA-256 is `901632af3589fc6dbcc5eb8cd451b34a439d83707da7dc13831a73e82a2e8414`. The current protocol, image and fixture digests, both validation reports, and every observation were checked against the planned schedule and independent expected output. Raw results were not modified.

## Campaign and validity

- Ryzen 7 7700X Linux workstation, CPU 0, SMT sibling CPU 8 not allocated; process affinity verified. Python 3.11.16, official wheels in fresh rootless containers. Powersave governor (amd-pstate-epp), unchanged.
- One million fact rows, 250,000 dimension rows, warm CSV/partitioned Parquet scans and resident-data high-cardinality aggregation. Output boundary: fully materialized canonical Arrow table. Reference hashing is outside measured phase.
- Six randomized blocks, three sentinel workloads, two endpoints per project (2022 and 2026), plus a duplicate latest-distribution A/A anchor in every workload/block. 162 planned, 162 observed, 162 valid.
- Campaign took 6 min 15.7 s after preflight; total measured workload wall time was 25.67 s. Median worker lifecycle 1.39 s (90th percentile 4.59 s); setup, independent output verification, container start/cleanup and other untimed steps dominate elapsed campaign cost.
- First two ten-second preflight windows had 3 and 1 swap-in pages; third qualified with zero swap, selected/core sibling busy fractions 0.51% and 0.20%, 22.58 GiB available. No OS configuration changes.
- All exact output hashes, affinity/thread checks, image IDs, pins, memory/swap/PID constraints, exits/cleanup, cache checks passed. All 648 checked input-file residency observations were 100% warm. Resident cases have no file-cache claim. No OOM or cgroup CPU throttling; minimum host available RAM in snapshots 22.32 GiB.

## Timings

Median milliseconds use six A-label replications for each endpoint. Speedup is the geometric mean of the six within-block older/newer runtime ratios, so values above one favor the newer release; it is not the ratio of displayed medians. Confidence intervals are two-sided paired t intervals on log-runtime ratios, exploratory and unadjusted for multiplicity.

| Project (older → newer) | Workload | Old median ms | New median ms | Paired speedup | 95% CI |
|---|---|---:|---:|---:|---:|
| pandas 1.5.2 → 3.1.2 | CSV read | 406.94 | 205.25 | 1.947 | [1.853, 2.045] |
| pandas | High-cardinality group-by | 118.48 | 84.31 | 1.446 | [1.223, 1.710] |
| pandas | Sales report | 293.08 | 187.53 | 1.571 | [1.504, 1.641] |
| Polars 0.15.9 → 2.2.0 | CSV read | 168.53 | 169.63 | 1.001 | [0.984, 1.019] |
| Polars | High-cardinality group-by | 197.83 | 117.24 | 1.667 | [1.558, 1.784] |
| Polars | Sales report | 139.19 | 76.22 | 1.830 | [1.810, 1.850] |
| DuckDB 0.6.1 → 2.0.1 | CSV read | 359.28 | 224.19 | 1.606 | [1.583, 1.630] |
| DuckDB | High-cardinality group-by | 46.77 | 62.48 | 0.795 | [0.682, 0.926] |
| DuckDB | Sales report | 85.48 | 90.93 | 0.938 | [0.925, 0.951] |

DuckDB's new group-by takes roughly 26% longer and its report roughly 6.6% longer for this particular data/contract, despite faster CSV ingestion. DuckDB still has the shortest median group-by at both endpoints. The tests cover Python-visible execution and Arrow conversion, not an isolated internal engine kernel. E.g., pandas CSV diagnostics show old object strings and new str dtype; NumPy and other pins can differ. These are plausible mechanisms to investigate, not confirmed explanations.

## Repeatability

| Project | Workload | A/A ratio (latest A / latest B) | 95% CI | Latest A CV | Latest B CV |
|---|---|---:|---:|---:|---:|
| pandas | CSV read | 0.942 | [0.878, 1.011] | 3.26% | 5.29% |
| pandas | High-cardinality group-by | 1.139 | [0.838, 1.549] | 14.28% | 17.11% |
| pandas | Sales report | 0.985 | [0.885, 1.095] | 5.59% | 8.99% |
| Polars | CSV read | 1.004 | [0.991, 1.017] | 0.64% | 0.79% |
| Polars | High-cardinality group-by | 1.030 | [0.952, 1.114] | 7.36% | 2.25% |
| Polars | Sales report | 0.975 | [0.912, 1.043] | 0.72% | 6.53% |
| DuckDB | CSV read | 1.002 | [0.981, 1.023] | 1.51% | 0.79% |
| DuckDB | High-cardinality group-by | 0.964 | [0.885, 1.050] | 0.87% | 8.82% |
| DuckDB | Sales report | 1.001 | [0.979, 1.024] | 1.97% | 0.83% |

Seven of nine point ratios fall within the proposed +/-5% practical flag. All nine intervals include 1; this is **not** proof of equivalence within +/-5%. pandas group-by is the clearest additional qualification target. Even its CPU/wall ratios are mostly near one; variability cannot simply be ascribed to descheduling.

First-block diagnostic: all seven nonzero phase cgroup I/O read measurements were in block 1, with 1–13 major faults per affected run and some reduced process CPU/wall ratios. For example DuckDB 0.6.1 group-by took 66.95 ms in block 1 and 46.51–47.80 ms thereafter; the latest duplicate had a similar first-block elevation. Warm input residency is not equivalent to warm executable/library pages, and the physical source of those reads is not established. Keep block 1 in primary results. A diagnostic recomputation on blocks 2–6 produces old/new ratios of 0.749 for DuckDB grouping (vs 0.795), 1.710 for Polars grouping (vs 1.667) and 1.429 for pandas grouping (vs 1.446); no directional changes. It is post hoc, not an exclusion rule. Pooling the latest A/B timings within blocks via their geometric mean also preserves all substantive directions (pandas CSV 1.890, pandas group 1.544, DuckDB group 0.780).

Observed CPU frequency snapshots range 2.99–5.50 GHz, not actual phase-average clock rates. Tctl snapshots 39.9–74.6 °C, label mapped to the current host k10temp sensor. No continuous host CPU/thermal/swap time series during execution; readiness is a preflight window, not a reservation. No PMU counters.

## Resource tradeoffs

Median process peak RSS (MiB, lifetime through end of measured phase, includes imports and setup; not phase-only peak):

| Project | CSV old → new | Group-by old → new | Report old → new |
|---|---:|---:|---:|
| pandas | 326.7 → 236.2 | 358.6 → 363.4 | 261.1 → 252.7 |
| Polars | 226.0 → 284.0 | 353.1 → 387.3 | 142.9 → 173.1 |
| DuckDB | 250.7 → 238.2 | 219.6 → 256.0 | 122.5 → 171.3 |

CPU-time medians generally track wall-time medians. Some workloads trade extra resident memory for speed; do not attribute RSS differences solely to operators. The resource accounting includes process user/system time, faults, cgroup memory/io and pressure, but sampled phase-only RSS and PMU counters remain unavailable.

## Recommendations before main pilot

1. Preserve this qualification intact. Before the next campaign, explicitly prewarm runtime code/library pages using untimed **tiny** fixture workloads for every version; keep fixture cache conditioning separate. Requalify and document this change prospectively; do not retrospectively drop block 1.
2. Investigate pandas grouping variability (CPU frequency, allocator/representation behavior, live host interference); repeat a targeted A/A qualification before deciding if ten main blocks are adequate. Record continuous host swap/load/thermal state where possible; retain the current preflight protocol as a baseline. Do not automatically change governor or system settings.
3. Validate all nine versions on the 5M fixture and qualify actual cold-file cases before main timing. The current run only exercises warm/resident conditions and single-core execution. No main 5M or multicore campaign authorized by the initial qualification run.
4. Check run-time cost after full correctness at 5M. Exact output hashing dominates the full-output cases: qualification CSV median worker duration ~4.37 s, measured phase median ~0.22 s. Investigate streaming/batched canonical hashing or another vetted independent verification implementation without changing the output contract or timing boundary. Do not replace correctness checks with output row count alone.
5. The research goal remains temporal software performance, not cross-project rankings or AI attribution. The intermediate cohorts and finer historical sampling are required for trends; this endpoint change across several years, with architectural/dependency changes, is not evidence of an AI-specific causal effect.
