# Dataframe performance follow-up: runtime conditioning and coverage

**2026-12-21 — staged offline; no new timing campaign run.** This follows the
completed 108-release monthly sentinel campaign. It changes the measurement
protocol deliberately; neither the original observations nor their schedule,
fixtures, wheel pins or old image context are replaced.

## Interactive results and convergence

Open [the standalone report](../analysis/dataframe/performance.html).
It embeds the 450 monthly project–workload rows (50 dates, three projects,
three workloads), with no fetch, CDN, server or installed visualization
dependency. It uses the same pastel palette and serif headings as the census
reports. The date range and synchronized month selection control chart
inspection; all months sharing a version reuse the same observations.
Metrics: wall latency, user+system CPU time, input throughput, normalized
speedup with paired intervals, lifetime RSS, and latency relative to the
fastest library for a task/month. The aggregate geometric-mean speedup
uses paired block log ratios, not medians.

For convergence, define the **spread** for a given month and workload as
max median latency / min median latency across the three libraries. Its ideal
value is 1. Aggregate by the geometric mean of the three spreads. We also
show each library's geometric mean distance to the fastest per-workload
library, and all three pairwise latency ratios. This avoids treating a
normalized improvement score as absolute performance or comparing milliseconds
of fundamentally different workloads. Convergence metrics are descriptive
ratios of independent cell medians, without uncertainty estimates; do not
infer causality from temporal changes.

| Workload | Nov 2022 | Dec 2024 | Dec 2025 | Dec 2026 | Full-period spread change |
|---|---:|---:|---:|---:|---:|
| CSV read | 2.22 | 2.97 | 2.25 | 1.32 | -40.5% |
| Group-by | 3.20 | 1.66 | 1.86 | 1.84 | -42.5% |
| Sales report | 3.16 | 2.48 | 2.54 | 2.21 | -30.0% |
| Equal-weight aggregate | 2.82 | 2.30 | 2.20 | 1.75 | -37.9% |

There is narrowing even before 2025. Recent CSV convergence is particularly
pronounced; group-by actually widens slightly from December 2024. Code
maturity, dependencies, changes in default algorithms, materialization
overhead and workload selection could all influence these results. The
first midpoint is before ChatGPT's November 30, 2022 launch, but a selected
release date is not the date performance work was developed.

Regenerate without timing:

```bash
python scripts/analyze-dataframe-monthly.py data/benchmark-local/dataframe-v1/monthly-run-01
python scripts/render-dataframe-performance.py data/benchmark-local/dataframe-v1/monthly-run-01
```

## Step 1: investigate runtime I/O

Reproducible read-only analysis of the existing raw results:

```bash
python scripts/analyze-dataframe-runtime-io.py data/benchmark-local/dataframe-v1/monthly-run-01
```

Outputs `analysis/runtime-io-diagnostics.json` within the local run. Across
1,998 valid observations (A and B), 1,628 had positive process read-bytes
and 1,628 had positive cgroup read counters; 1,588 incurred major faults.
Median process read volume 1.92 MiB (90th percentile 13.64 MiB); median five
major faults and median wall-minus-CPU time 4.47 ms. Crucially, this also
occurs in the **resident-input** group workload, where reads of the fact
dataset are not intended in the timed boundary:

| Library | Positive read trials | Major fault trials | Median process read MiB |
|---|---:|---:|---:|
| DuckDB | 180/192 (93.8%) | 177/192 | 1.96 |
| pandas | 60/168 (35.7%) | 60/168 | 0.00 |
| Polars | 280/306 (91.5%) | 278/306 | 2.71 |

Identical counts of positive process and cgroup reads support a real read
phenomenon rather than merely stacked-device byte double-accounting. They
do not establish which exact files are read or whether faults caused latency
differences. Native library/code pages, lazy runtime imports, engine caches,
and other runtime activity are plausible. The original warm-file verifier
covers input files only; do not label that track genuinely cold code.

### Independently randomized conditioning arms

New protocol `dataframe-followup-v2` under
`config/benchmarks/dataframe-followup/`, using selected monthly releases from
November 2022, December 2024, December 2025 and December 2026: 12 environments.

| Month | pandas | Polars | DuckDB |
|---|---|---|---|
| 2022-11 | 1.5.1 | 0.14.28 | 0.6.0 |
| 2024-12 | 2.2.3 | 1.17.1 | 1.1.3 |
| 2025-12 | 2.3.3 | 1.36.1 | 1.4.3 |
| 2026-12 | 3.1.2 | 2.2.0 | 2.0.1 |

The `runtime-probe` stage independently randomizes the two arms across
release/workload cells within six blocks (432 observations):
- **First-use:** a fresh container/process and adapter instance; imports or
  resident-input preparation excluded as before. No same-task warmup. Runtime
  file pages might already be cached by prior workers, so no claim of cold code.
- **Hot-runtime:** a fresh container/process and adapter instance, prewarm
  input files if applicable, run the identical operation once untimed, discard
  materialized result, run GC, reuse the prepared inputs and connection.
  All resident operations in the adapters are non-mutating. Then apply and
  verify the scheduled cache state again; this includes scoped eviction for
  hot-runtime cold-file cases in later expanded stages. If a retained mapping
  prevents cache eviction, fail closed rather than silently change the task.
  No elapsed timing of the warmup, but record its CPU/fault/I/O counters. In
  correctness validation compare *both* full output digests to the independent
  reference. In measured mode check the warmup row count, then verify the
  measured output digest after the timer.

No A/A anchor in this *conditioning* experiment; its paired arms test a
different hypothesis and are not interchangeable A/A repeats.
Keep the old first-use observations separate because the revised probe has
new instrumentation, schedule and context. Re-establish file residency
immediately before the timed boundary in both arms. The hot arm captures
steady-state consequences of all warmup effects (allocator state, engine
initialization/caches, threadpool, code pages); it cannot isolate one of
those mechanisms on its own. Validation may run several cases in one
process, but each timed observation starts a new container and process.

### Diagnostic instrumentation

Retain phase CPU time, wall time, major/minor faults, process/cgroup I/O,
host clocks (worker envelope), and cgroup pressure snapshots. For the
probe, additionally read `/proc/self/smaps` before final input-cache
conditioning and after the timed phase. Categorize mapped regions by dataset,
target environment, system runtime, scratch, anonymous/special, and other;
record per-path and per-class mapped sizes and RSS deltas. The snapshots
are outside timing and show residency changes, not exact attribution of
block reads or major faults to particular files.

For new stages, optionally reset only the worker's RSS high-water mark via
`/proc/self/clear_refs` value 5 immediately before the timed phase, report
post-phase `VmHWM` as `phase_rss_peak_kernel_hwm_bytes` (includes current
resident baseline, approximate phase boundary), and reconstruct the legacy
lifetime peak from pre-reset and post-phase maxima. If kernel support or
container permission is absent, report null and the reason; never substitute
lifetime peak for phase peak. No extra sampling thread on the measured single
CPU, no privileged perf events, no global cache operations. PMU is still a
future separately-qualified diagnostic. Kernel references:
[proc_pid_clear_refs(5)](https://man7.org/linux/man-pages/man5/proc_pid_clear_refs.5.html),
[proc_pid_smaps(5)](https://man7.org/linux/man-pages/man5/proc_pid_smaps.5.html).

The existing raw campaign cannot establish exact I/O provenance. A focused
new run and comparison of read incidence, volumes, clocks, CPU/wall latency
and mapping deltas is needed. If I/O persists, consider separate tracing
runs with syscall tracing or privileged kernel tracing only with explicit
authorization; do not mix traced timings into primary measurements.

## Step 2: expanded workload basket

The twelve logical workloads were already implemented for nine earlier
qualification releases, with a frozen independently generated SQLite
reference; broaden their validation to the new stratified endpoints. We
retain exact historical native API routes and the canonical Arrow result
contract. No new feature unavailable at the endpoints is introduced.

| Tier | Workload | Input state |
|---|---|---|
| Primitive | Read CSV | Warm / cold files |
| Primitive | Read Parquet | Warm / cold files |
| Operator | Filter and project | Resident |
| Operator | Filter, sort, top 1,000 | Resident |
| Operator | Low-cardinality group by channel | Resident |
| Operator | High-cardinality group by customer | Resident |
| Operator | Inner dimension join | Resident |
| Operator | Distinct customer/product pairs | Resident |
| Workflow | Multi-file sales report (scan/filter/join/group/sort) | Warm / cold files |

Twelve total cases (three original sentinels, nine additional).
Use the existing frozen 1M and 5M fixtures independently. Four expanded
stages are prepared, not automatically executed:

| Stage | Rows | Runtime arm | Observations |
|---|---:|---|---:|
| runtime-probe | 1M | Both | 432 |
| expanded-first-use | 1M | First-use | 918 |
| expanded-hot-runtime | 1M | Hot-runtime | 918 |
| expanded-5m-first-use | 5M | First-use | 918 |
| expanded-5m-hot-runtime | 5M | Hot-runtime | 918 |

Each expanded stage: 12 environments x 12 cases x 6 blocks = 864 main
observations, 54 latest-release A/A anchors on the three original sentinel
cases. The probe will inform which runtime arm to choose; no automatic
selection or execution of the other stages. Start at 1M; 5M is a separate
subsequent scale, not a pooled observation. Consider more repetitions for
noisy cells after the pilot and before collecting the full 108-version panel.
The proposal is a design/coverage pilot, not the whole monthly panel yet.
At the old 2.28 seconds per observation, the probe would take 16.4 minutes
plus warmup/diagnostic overhead (roughly 17–20 minutes). An expanded 1M stage
would be at least ~35 minutes if the old average carries over; cold I/O,
larger materialized outputs, and hot warmups may extend this. Builds and
untimed validation add time. The 5M duration needs to be re-estimated.

## Preparation and execution

The follow-up configuration is frozen with protocol SHA-256
`25a9829b9db8ffd6b50eda19c827cd58be03f796c696695200c4f04715dbf7de`.
The offline stage script selects the 12 exact monthly environment records,
hardlinks/copies their already-acquired wheels, re-verifies archive digests,
RECORD, METADATA and dependency requirements, checks the three fixture
manifests and hashes, and stages a new image context. Old context and data
are preserved. No network fetch or target package import during this setup.

In a normal desktop terminal (the managed session previously could not
start rootless Podman), run the first stage's correctness gates:

```bash
bash scripts/run-dataframe-followup.sh --validate runtime-probe
```

This builds 12 new offline images only if needed, validates 72 cases on tiny
and 72 on the 1M fixture, and exits without timed workers. The new hot arm
checks warmup correctness as well, so 108 materializations per fixture.
The existing image and validation checks require matching protocol, context,
images, fixture, CPU binding, cache and arms; failed output is preserved.
On approval and successful validation:

```bash
bash scripts/run-dataframe-followup.sh --execute runtime-probe
```

Then summarize without running anything:

```bash
uv run lh bench dataframe-summary data/benchmark-local/dataframe-v1/followup-runtime-probe-run-01
```

The summary separates first-use and hot-runtime release comparisons and
produces paired first-use/hot ratios with 95% intervals plus read, fault,
CPU and phase RSS diagnostics, plus median mapped-RSS changes by category and the top ten mapped-file deltas per cell when available. Full smaps deltas remain in raw observations.
Review the probe before choosing one of the expanded stages, then explicitly
validate and execute that stage with the same wrapper. The expanded
wrapper checks that a valid complete probe exists before timing. It never
automatically starts the next campaign.

The 5M or expanded hot/cold variants still require runtime qualification,
particularly cache eviction after warmup and historical native API
compatibility. No assumption of successful qualification is made.

## Verification of preparation

- Original 1,998-job historical schedule reproduces exactly; raw observed
  SHA-256 unchanged.
- The generated standalone dashboard was rendered in headless Firefox at
  desktop and mobile widths; tested measure and date-range changes,
  interval toggle, logarithmic scale, synchronized month selection,
  single-month view, and reset.
- Offline context staged and reverified against current worker code and
  wheel/fixture hashes. Targeted tests cover the balanced plans, exact
  arm-specific validation gate, mocked warmup/cold eviction sequencing,
  fail-closed cache failure, mapping parser and paired arm summary.
  These unit tests do not establish native-package runtime compatibility.

## Handoff status (2026-12-21)

The runtime-probe tiny and 1M correctness reports are both valid; the twelve
follow-up images exist. The owner will run timing later. No timed runtime
probe directory exists as of handoff. See [current performance handoff](performance_handoff.md)
for the verified commands and next-stage decision rules, including the
separate legacy multicore pilot. Preserve existing results and choose the
expanded arm only after probe review.
