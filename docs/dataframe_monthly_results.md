# Monthly dataframe sentinel results (run 01)

**2026-12-21 — completed and inspected.** This is the first dense longitudinal
performance panel, not a causal estimate of AI's contribution. Raw results
remain under the ignored local benchmark directory.

## Campaign and gates

- Frozen monthly midpoint panel: November 2022–December 2026, 50 dates,
  150 project-month selections, 108 distinct releases (27 pandas, 50 Polars,
  31 DuckDB). Months sharing a release reuse its observations rather than
  adding pseudo-replicates.
- Three common workloads, 1M fact rows, a single pinned logical CPU, six
  randomized complete blocks, 1,944 A observations and 54 latest-release
  A/A observations. The common contract materializes and canonicalizes Arrow
  output; results are not pure native-engine microbenchmarks.
- Both untimed validation reports were valid (324 cases each); all 1,998
  timed observations completed with matching expected output row count/hash.
  The raw SHA-256, schedule, image identities, affinity, limits, clean exits,
  process cleanup and warm-file eligibility were checked. There were 7,992
  warm-file before/after pairs (15,984 residency readings), each 100%
  resident. The group workload uses prepared resident input.
- Timing campaign elapsed **4,558.697 s (75m 59s)**. Total measured workload
  phases: 343.758 s, or 7.54% of the elapsed campaign. The remainder is
  worker/container orchestration, preparation and verification; the duration
  does not include the earlier image builds and untimed validation gates.
- Raw observations: `data/benchmark-local/dataframe-v1/monthly-run-01/runs.jsonl`
  (SHA-256 `58986b2373fa5fe6a821578567f36d0283126c16033c9377ab355c331ec9368c`).
  Previous qualification data were not pooled.

## Latency by workload

Single-core timings include result materialization and the common Arrow
conversion/casts (per the frozen contract). Medians are descriptive; speedup
is the geometric mean of the **six paired old/new block ratios**, so it is not
necessarily identical to the ratio of the two medians. Intervals are
unadjusted 95% Student-t intervals on the six log ratios (df=5).
Greater than 1 means faster; less than 1 means slower.

| Project | Workload | Nov 22 median ms | Dec 24 median ms | Dec 25 median ms | Dec 26 median ms | Full-period speedup [95% CI] |
|---|---|---:|---:|---:|---:|---|
| pandas | CSV read | 394.65 | 526.40 | 406.47 | 207.01 | 1.941 [1.855, 2.032] |
| pandas | High-cardinality group | 98.15 | 87.30 | 82.39 | 69.53 | 1.505 [1.129, 2.006] |
| pandas | Sales report | 292.98 | 263.44 | 252.62 | 190.41 | 1.560 [1.440, 1.690] |
| Polars | CSV read | 178.05 | 177.27 | 180.42 | 172.16 | 1.043 [0.997, 1.091] |
| Polars | High-cardinality group | 172.88 | 129.51 | 127.58 | 124.52 | 1.419 [1.317, 1.530] |
| Polars | Sales report | 144.65 | 106.08 | 118.33 | 86.14 | 1.585 [1.269, 1.979] |
| DuckDB | CSV read | 360.41 | 256.02 | 229.33 | 226.88 | 1.601 [1.561, 1.642] |
| DuckDB | High-cardinality group | 53.98 | 78.15 | 68.60 | 67.56 | 0.776 [0.664, 0.907] |
| DuckDB | Sales report | 92.82 | 122.65 | 99.44 | 95.83 | 0.976 [0.900, 1.059] |

Selected endpoints (Nov 22 / Dec 24 / Dec 25 / Dec 26):
pandas 1.5.1 / 2.2.3 / 2.3.3 / 3.1.2;
Polars 0.14.28 / 1.17.1 / 1.36.1 / 2.2.0;
DuckDB 0.6.0 / 1.1.3 / 1.4.3 / 2.0.1.

## Calendar-period acceleration

Equal-weight geometric means across the three workloads for a project,
and across the nine project-workloads for the combined index. For intervals,
average log ratios within each randomized block before computing the six-block
interval; do not pretend there are nine independent experiments per block.
The first period has 25 months, the next two 12 months each.

| Scope | Nov 22–Dec 24 | Dec 24–Dec 25 | Dec 25–Dec 26 | Dec 24–Dec 26 | Nov 22–Dec 26 |
|---|---:|---:|---:|---:|---:|
| pandas | 1.027 | 1.125 | 1.435 | 1.614 | 1.658 |
| Polars | 1.179 | 1.008 | 1.118 | 1.127 | 1.329 |
| DuckDB | 0.900 | 1.142 | 1.038 | 1.185 | 1.067 |
| All | 1.029 | 1.090 | 1.185 | 1.292 | 1.330 |

All-workload full-period interval: [1.269, 1.393]. Dec 24–Dec 26:
1.292 [1.244, 1.342]. Annualized improvement before 2025: 1.4%;
2025–26: 13.7%. Relative annualized speedup multiplier (later vs earlier)
is 1.121 [1.093, 1.150], conditional on these exact endpoints and workloads.
These intervals reflect run-to-run variation, not uncertainty about the
choice of projects, workloads, period boundaries, hardware or attribution.

pandas dominates, but the descriptive pattern survives removing pandas
CSV (1.066 in the first 25 months vs 1.189 in the most recent 24), or
removing pandas entirely (1.030 vs 1.156). By workload, the 2025–26
speedups are 1.427 CSV, 1.143 group, and 1.323 report. Relative to the
2022–24 period, acceleration is not universal: Polars annualized
improvement goes from 8.2% to 6.2%. DuckDB recovers from earlier regressions.
No causal interpretation or post-hoc selection of a preferred changepoint.

### Selected release changes

These are selected month's midpoint versions, not necessarily consecutive
upstream releases. All intervals are exploratory and unadjusted for multiple
comparisons; investigate actual release changes before attribution.

| First selected month | Project/workload | Older → newer | Speedup [95% CI] |
|---|---|---|---|
| 2026-11 | Pandas CSV | 3.0.6 → 3.1.1 | 1.672 [1.543, 1.812] |
| 2026-11 | Pandas group | 3.0.6 → 3.1.1 | 0.745 [0.600, 0.926] |
| 2025-06 | Pandas CSV | 2.2.3 → 2.3.0 | 1.328 [1.272, 1.385] |
| 2024-02 | Pandas CSV | 2.1.4 → 2.2.0 | 0.739 [0.678, 0.804] |
| 2024-02 | DuckDB CSV | 0.9.2 → 0.10.0 | 1.431 [1.384, 1.480] |
| 2023-02 | DuckDB group | 0.6.1 → 0.7.0 | 0.624 [0.559, 0.697] |
| 2023-06 | Polars group | 0.17.13 → 0.18.2 | 1.430 [1.319, 1.551] |
| 2026-12 | Polars CSV | 2.1.0 → 2.2.0 | 1.188 [1.165, 1.210] |

Large early-period changes demonstrate that improvements/regressions occurred
before broad adoption of modern coding agents. Do not equate the newest
version with the fastest, nor a single workload with a whole project.

## Measurement diagnostics and limitations

- All nine latest-release A/A confidence intervals contain 1. Seven point
  estimates lie within ±5% of 1; pandas CSV A/B is 0.939 [0.863, 1.021],
  pandas group 1.181 [0.831, 1.678]. These are not equivalence tests.
- Median A-cell latency CV 4.59% (324 version/case cells); 90th percentile
  17.93% (inclusive quantile). 150 exceed 5%, 69 exceed 10%, 29 exceed
  20%. Six blocks suffice to identify many large changes, not precise
  percentage-level movement everywhere.
- **Warm input does not imply warm code/runtime pages.** 1,628/1,998 timed
  phases had positive cgroup read-byte deltas, 1,588 had major faults.
  Positive read counts by block: 255, 264, 257, 247, 303, 302 of 333.
  This persists beyond the first block. The exact source of the I/O is
  unverified; mapped native libraries, imported code or related runtime files
  are plausible despite successfully prewarmed dataset pages. Stacked block
  devices may also double-account bytes, so use process read bytes for
  descriptive volume and cgroup positive counts for incidence.
- CPU-time diagnostic (user+system) closely agrees with the wall-time
  aggregate: 1.327 full period, 1.263 recent 24 months vs wall-time 1.330
  and 1.292. The large pandas 3.0.6→3.1.1 CSV effect is 1.673 on CPU time,
  essentially identical to wall time. This does not eliminate cache,
  frequency, or dependency confounds.
- Host readiness passed on the second check, after a swap-in page on the
  first. During worker envelopes (not isolated timed phases), host swap
  counters increased by 451 pages in and 602 out, over 45 and 7 workers
  respectively. No container swap allowed; no OOM or CPU throttling.
  Host snapshots cover worker envelopes, not the entire campaign.
- Process lifetime peak RSS includes pre-phase preparation, not isolated
  phase allocations. Example: pandas CSV dropped 326→236 MiB while
  Polars group increased 307→385 MiB despite becoming faster. Exact
  sampled phase-only RSS and hardware PMU counters are unavailable.
- Pinned CPython and Arrow limit drift; pandas uses NumPy 1.26.4 before
  pandas 3 and 2.2.6 starting with pandas 3. This dependency discontinuity
  means comparisons across that threshold concern the pinned functioning
  stack, not only changes in pandas. Library wheel/toolchain and
  project-specific adapter paths also vary across releases.
- Single machine (Ryzen 7 7700X), single core, fixed fixture and three
  sentinel workloads: repeat on other hardware and broader real workflows
  before generalizing to whole projects or OSS.

## Recommended next steps (not yet executed)

1. Inspect release notes, commit history, and native code for major changes
   and regressions. In particular, test the 3.0.6→3.1.1 pandas transition
   for CSV vs group; pin compatible dependencies when possible and inspect
   native vs Arrow result boundaries. The observed dates are release
   selection dates, not the dates work was undertaken.
2. Separate cold-runtime/warm-data first-use from hot-runtime/warm-data
   execution: compare the original protocol with an untimed same-operation
   warmup inside each worker, then reset equivalent input state and reverify
   outputs/cache. Keep the new protocol/version and results separate.
   Measure major faults, disk reads, CPU time, clocks and per-phase RSS.
   Use a focused sentinel subset before repeating the 108-release panel.
3. Re-test noisy cells and important changes with prespecified larger fixed
   blocks and more A/A checks (not stopping after significance), and expand
   to other realistic workloads, larger inputs, multi-core and native-result
   tracks. Preserve the three existing sentinels.
4. Keep release-month reuse explicit, use rolling and fixed-period summaries
   with sensitivity to endpoints/project/workload weighting, and avoid
   interpreting the conditional intervals as a causal identification strategy.
   Expand to other project families and hardware before extrapolating.

## Reproduce analysis (no new benchmarks)

```bash
python scripts/analyze-dataframe-monthly.py data/benchmark-local/dataframe-v1/monthly-run-01
```

The standard-library-only script checks the completed raw campaign and writes
only derived files in the local run's `analysis/` directory:
`analysis-summary.json`, `release_cells.csv`, `monthly_panel.csv` (450
rows), `adjacent_effects.csv`, `project_index.csv` (200 monthly
scope rows including the aggregate), `period_effects.csv`,
`period_index.csv`, and `sensitivity.csv`. The release table explicitly
labels A and B; all speedup series use A only, no minimum selection or
post-hoc exclusion of noisy trials.
