# Handoff: longitudinal software performance research (2026-12-21)

**Read this first for Phase 2.** This is the state at the end of the
performance research session. For the separate census project and standing
data/credential policies see [census handoff](handoff.md). Do not assume the
older census handoff is a current inventory of Phase 2.

## 1. Objective and decisions agreed with the owner

- Study how released open-source software performance changes on fixed
  hardware, and whether improvement rates or within-domain performance gaps
  change in the AI coding era. This is descriptive/weak proxy evidence, not
  an estimate of the share of improvements caused by AI. AI adoption differs
  across domains and projects; reverse causation, selection, release cadence,
  maturity, dependency evolution and hardware-specific optimizations remain.
- Start with Python interfaces to pandas, Polars and DuckDB, then scientific
  computing and JSON serialization. Prefer real high-level user workflows
  with common output semantics; use primitive diagnostics to explain them.
  Same task/API semantics across versions; record API introductions and
  incompatible cells instead of fabricating measurements. Include regressions.
- Select highest stable version available at each exclusive UTC monthly
  midpoint from Nov 2022 through Dec 2026 (50 dates); use actual distinct
  releases with repeated months mapped to their measurements. Current PyPI
  yank status is not historical yank history. Do not silently fall back on
  environment failures. Freeze protocols, fixture hashes and wheel locks.
- Ryzen 7 7700X desktop, Linux, initially one pinned physical core (one
  logical CPU, CPU 0), with its SMT sibling idle. Debian Bookworm glibc
  base and fixed CPython in original dataframe panel. Resource isolation
  and exact output correctness before timing; no global cache drops or
  automatic disabling of swap. Use different hardware as separate cohorts.
- Added 2026-12-23: the owner's MacBook Air M4 is the second cohort, running
  the same releases and workloads natively on macOS. The aim is to compare trends
  between machines, not device speed. Its timings are never pooled with
  the desktop's. All seven stages were timed with the owner's approval; reruns need a
  new one. See the [results](macbook_results.md).
- The owner asked to do expansion workstreams 1–4 (release history and
  compatibility, real datasets, PR evidence, reusable infrastructure),
  **skip workstream 5 (optimization-suitability scoring) for now**.
  The owner will run the next benchmarks later. Do not launch timed
  benchmarks, expensive builds or full downloads on the owner's behalf
  without a fresh go-ahead.

## 2. Completed evidence and practical findings

| Item | State |
|---|---|
| Initial qualification | 162 observations; see [results](dataframe_qualification_results.md). |
| Monthly sentinel run | 1,998/1,998 valid; 108 releases, three 1M-row workflows, six blocks, 54 A/A anchors, 75m 59s elapsed (2.28 s/observation total). |
| Runtime probe | 12 images present; both tiny and 1M correctness gates valid; **not timed**. |
| Expanded 12-case stages | Configurations exist; require new stage-specific validation; **not timed**. |
| Multicore stage | Existing nine environments cover it; four physical cores, 5M rows, three cases, ten blocks; new stage-specific correctness needed. **Not timed**. |
| External archives | ClickHouse, pandas ASV and H2O candidate panel analyses complete, archive limitations documented. |
| Serialization | 81 releases locked, built and correctness-checked on tiny and standard fixtures; see [qualification](serialization_pilot_proposal.md#environment-qualification). Timing runner ready, `runtime-probe` stage first; **not timed**. |
| Scientific | Draft fixture generators, native task contracts, candidate release grid and tests. No historical environments qualified or timed. |
| MacBook Air M4 cohort | [Native harness built](macbook_benchmarks.md#status); 184 releases and the stdlib control correctness-checked on inputs identical to the desktop's. **Seven planned and two added stages timed**; stage 1 failed its noise limit, hot runtime was steadiest ([results](macbook_results.md)). |

Monthly raw source:
`data/benchmark-local/dataframe-v1/monthly-run-01/runs.jsonl`
(SHA-256 `58986b2373fa5fe6a821578567f36d0283126c16033c9377ab355c331ec9368c`).
Preserve this and its manifest/summary and validation receipts. The companion
`summary.json` was rechecked: planned=observed=valid=1998.

Equal-weight three-case speedups: pooled 2025 1.090x, 2026 1.185x;
pandas 2026 1.435x, Polars 1.118x, DuckDB 1.038x. Full-period pooled
1.330x. These use paired log-ratios or equal-weight case aggregates
as described in [monthly results](dataframe_monthly_results.md).
The pandas–DuckDB absolute geometric mean gap over three case medians
fell from 1.85x in Nov 2022 to 1.31x in Dec 2026; pandas–Polars from
1.99x to 1.68x. Not general-purpose rankings. Large CSV jumps explain much
of pandas 2026; also group regression. Earlier DuckDB CSV improvement in
2024 is an important counterexample to an AI-era-only explanation.
Warm input did not imply warm runtime pages: 1,628 measured phases had
positive cgroup reads and 1,588 had major faults. Probe this first.

### Read and reproduce (offline, no timings)

- [Monthly results](dataframe_monthly_results.md) — definitive raw panel.
- [Temporal analysis and convergence](performance_temporal_analysis.md) —
  adjacent version effects, period rates, A/A diagnostics, external analyses,
  development-panel coverage.
- [Release mechanisms](dataframe_release_mechanisms.md) — pandas 3.1 CSV
  improvements, Polars, DuckDB, dependencies and candidate PRs.
- [External analysis](performance_external_analysis_2026-12-21.md) and
  [archive audit](performance_public_snapshot_2026-12-21.md) — public comparators,
  not equivalent to local fixed-hardware evidence until audited.
- `POLARS_MAX_THREADS=4 .venv/bin/python scripts/analyze-performance-temporal.py`
  creates `data/derived/performance-temporal/` tables from existing results.
- `POLARS_MAX_THREADS=2 .venv/bin/python scripts/analyze-dataframe-release-mechanisms.py`
  creates `data/derived/performance-release-mechanisms/` transition/PR tables.
  Inspect script output semantics before rerunning; preserve raw data.

### Interactive reports already in this checkout

Performance report: [analysis/dataframe/performance.html](../analysis/dataframe/performance.html).
Its template is `analysis/dataframe/template.html`; template is not a
separate finished report. Build paths in
[monthly results](dataframe_monthly_results.md).
Separate census dashboards: [index](../analysis/census/index.html),
[PR shape](../analysis/census/pr-shape.html),
[review](../analysis/census/review.html),
[cases](../analysis/census/cases.html),
[follow-up](../analysis/census/followup.html),
[overall dashboard](../analysis/dashboard/index.html).
Public variants under `analysis/census/public/`. Do not imply any
external sharing or collaboration has been arranged. Owner mentioned
drafting outreach to Epoch AI; no email was sent by this session.

## 3. Immediate next runs (owner terminal, sequential)

Start in `~/Documents/cases/little-helper`. The managed session previously
could not use rootless Podman (`chmod /run/user/1000/libpod: read-only file system`
or namespace failure). Do not weaken isolation. Host readiness gate requires
at least 16 GiB available RAM, <=5% utilization on each selected CPU and SMT
sibling, zero swap activity over ten seconds. Up to six attempts before
failure; no settings automatically changed. Swap occupancy alone is not
active swapping. Re-run in ordinary desktop terminal when idle, not inside
an unrelated cloud workspace; do not run campaigns concurrently.

### First: runtime-probe (17–20 min estimated)

```bash
cd ~/Documents/cases/little-helper
bash scripts/run-dataframe-followup.sh --execute runtime-probe
uv run lh bench dataframe-summary data/benchmark-local/dataframe-v1/followup-runtime-probe-run-01
```

Validated reports already exist at
`data/benchmark-local/dataframe-v1/validate-followup-runtime-probe-{tiny,1m}/validation.json`;
wrapper reuses only exact matching reports. Follow-up frozen protocol
SHA-256 `25a9829b9db8ffd6b50eda19c827cd58be03f796c696695200c4f04715dbf7de`.
432 observations: 12 releases x 3 sentinel tasks x 2 runtime conditions
x 6 blocks. Verify all valid, compare paired hot/first-use ratios, CPU
time, mapped RSS, major/minor faults, read incidence, latency variance
by workload/release. Do not choose the arm by which shows greater
historical improvement. Choose on realistic use case, measurement
stability, correctness, cache diagnostics and scope; report both probe arms.

### Second: expanded 1M (35–60 min estimated, after reviewing probe)

12 releases x 12 workloads x 6 blocks + 54 A/A anchors = 918 observations.
Choose **one** arm as the primary initial expansion; other arm is separate.

```bash
# First-use option
bash scripts/run-dataframe-followup.sh --validate expanded-first-use &&
bash scripts/run-dataframe-followup.sh --execute expanded-first-use

# Alternatively: hot-runtime option
bash scripts/run-dataframe-followup.sh --validate expanded-hot-runtime &&
bash scripts/run-dataframe-followup.sh --execute expanded-hot-runtime
```

Summary: `uv run lh bench dataframe-summary data/benchmark-local/dataframe-v1/followup-expanded-first-use-run-01`
(or `followup-expanded-hot-runtime-run-01`). 5M stages separately exist
as `expanded-5m-first-use` and `expanded-5m-hot-runtime`; re-estimate time,
validate them and do not pool with 1M. All wrappers preserve old output
directories and fail closed on incorrect results. A partial/failed
campaign must be retained and inspected; do not delete it just to retry.
Details: [follow-up protocol](dataframe_followup.md).

### Third: optional legacy four-core sensitivity (20–40 min estimated)

This uses earlier pilot protocol (nine versions, 5M, group-high,
join-dimension, sales-report-warm), not the 12-release 1M follow-up.
CPUs 0,1,2,3 are four distinct physical cores (siblings 8,9,10,11;
verified by lscpu). A matched one-core 5M control is needed for a valid
thread-scaling comparison; the legacy four-core stage by itself measures
historical performance conditional on four cores. No 8-core stage yet.

```bash
ROOT=data/benchmark-local/dataframe-v1
PROTOCOL=config/benchmarks/dataframe-pilot-protocol.json
uv run lh bench dataframe-validate --protocol "$PROTOCOL" \
  --context "$ROOT/image-context-arrowfix" --images "$ROOT/images-arrowfix.json" \
  --fixture "$ROOT/fixture-tiny" --stage multicore --cpus 0,1,2,3 --tiny \
  --output "$ROOT/validate-multicore-tiny" &&
uv run lh bench dataframe-validate --protocol "$PROTOCOL" \
  --context "$ROOT/image-context-arrowfix" --images "$ROOT/images-arrowfix.json" \
  --fixture "$ROOT/fixture-5m" --stage multicore --cpus 0,1,2,3 \
  --output "$ROOT/validate-multicore-5m" &&
uv run lh bench dataframe-run --protocol "$PROTOCOL" \
  --context "$ROOT/image-context-arrowfix" --images "$ROOT/images-arrowfix.json" \
  --fixture "$ROOT/fixture-5m" --stage multicore --cpus 0,1,2,3 \
  --validation "$ROOT/validate-multicore-5m/validation.json" \
  --tiny-fixture "$ROOT/fixture-tiny" \
  --tiny-validation "$ROOT/validate-multicore-tiny/validation.json" \
  --output "$ROOT/multicore-run-01" \
  --approve-protocol-sha256 12a513ef3fa646db4db408bb4632688215ea59548f29f383eb0cf91065e5fbd6 \
  --execute
```

`uv run lh bench dataframe-summary "$ROOT/multicore-run-01"`.
These are estimates only, excluding substantial rebuilds, and the larger
fixture/parallel performance is unqualified. All next stages are pending.
Proposed targeted parser/conversion-only, dependency bridge, integer/string
composition and 3.1 regression diagnosis need separate qualified protocols;
do not claim the existing expanded basket isolates individual mechanisms.

## 4. Expansion status, saved inputs and next engineering

### Workstream 1 — package calendars and environments

`config/benchmarks/expansion-monthly-2026-12-21/{monthly.csv,preferred-wheels.json,provenance.json}`
verified against all seven archived full PyPI JSON inputs:
`data/benchmark-local/package-metadata/2026-12-21/`.
Shared release functions in `src/little_helper/performance/package_panel.py`,
used by `scientific_plan.py` and `serialization_plan.py`.
Reproduce in a **new output directory**:
```bash
.venv/bin/python scripts/build-expansion-package-panel.py \
  data/benchmark-local/package-metadata/2026-12-21 /tmp/expansion-panel-rebuild
```

| Project | Nov 2022 | Dec 2026 | Distinct | 3.11 months | 3.13 months | Overlap |
|---|---|---|---:|---:|---:|---:|
| NumPy | 1.23.4 | 2.5.5 | 38 | 44 | 28 | 22 |
| SciPy | 1.9.3 | 1.18.1 | 23 | 44 | 28 | 22 |
| scikit-learn | 1.1.3 | 1.10.0 | 22 | 49 | 27 | 26 |
| orjson | 3.8.1 | 3.13.0 | 36 | 50 | 29 | 29 |
| ujson | 5.5.0 | 6.1.0 | 12 | 50 | 32 | 32 |
| python-rapidjson | 1.9 | 1.26 | 15 | 50 | 31 | 31 |
| msgspec | 0.9.1 | 0.23.0 | 18 | 50 | 24 | 24 |

700 package-month-interpreter cells, 164 distinct versions, 240 distinct
preferred wheel/interpreter environments. Candidates only. 3.11.16 and
3.13.0 are hypothetical fixed-runtime targets, not runtimes available at
every historical cutoff. Scientific packages require overlapping interpreter
cohorts; do not splice at the coverage break. Serializer 3.11 continuity
is promising; use same-runtime stdlib json control. Candidate wheel
selection targets x86-64 manylinux glibc <=2.36. Some releases can be
available while no compatible wheel was available then.

Nine anchor release-specific JSON files archived under
`package-metadata/2026-12-21/anchors/`: NumPy 1.23.4/2.2.0/2.3.5,
SciPy 1.9.3/1.14.1/1.16.3, sklearn 1.1.3/1.6.0/1.8.0.
Dec 2026 anchor acquisition failed during disconnection; retry missing
2.5.5 / 1.18.1 / 1.10.0 from PyPI as appropriate. No actual dependency
compatibility script was saved. Next: check release-level requirements,
then wheel METADATA and transitive closure, selected-wheel upload dates,
BLAS/LAPACK/OpenMP identity and ABI, actual immutable builds. Separate
constant-compatible vs contemporaneous dependency arm. No source builds
or wheel installs done for these packages.

### Workstream 2 — realistic inputs

Two raw files acquired (not tracked). Source URL, exact size/hash and
content counts recorded in [expansion input inventory](performance_expansion_inputs.md).
Prepare deterministic splits and input contracts; freeze transformed
hashes before benchmarking. UCI Covertype and NYC taxi data remain
candidates, not acquired. Keep analytic synthetic cases alongside realistic
cases. Do not claim license rights for third-party network-origin data
without verifying. Real adapters not implemented.

### Workstream 3 — AI-related PR evidence

Eleven public PR detail JSON files under
`data/benchmark-local/pr-evidence/2026-12-21/`: pandas 64347, 64515,
65283, 65347, 66274, 68379, 68380; Polars 30414, 30597, 30626, 30639.
See inventory for hashes and URLs. Acquired before disconnect; no evidence
classification script saved. No commit list/comments/diffs or reviewer
context acquired. Reuse `src/little_helper/classify/ai_markers.py` rules,
record marker source and scope, independently adjudicate explicit author
implementation disclosure vs AI review/drafting/bot tooling, ambiguities,
and not observed (never equate to human-only). Preserve PR-to-release
ancestry verification and matched comparator sample including earlier
changes/regressions. Avoid name/style inference. Publish aggregate counts
or privacy-preserving fields only. Census normalized archive is in private
Spaces; local checkout may have only metadata. Check no crawl active and
respect standing one-stream rule before more API calls. Current public
sample was selected for performance mechanisms, so not an adoption
prevalence estimator.

### Workstream 4 — shared infrastructure

Shared release panel selection is implemented. Other generalization remains
draft: scientific fixture generation and `prepare_case` with independent
numerical checks; serialization cases and standalone untimed validator.
Read [scientific proposal](scientific_computing_pilot_proposal.md) and
[serialization proposal](serialization_pilot_proposal.md).
Serialization now has verified wheels, images and untimed validation
receipts (`serialization_backend.py`) and a gated
[timing runner](serialization_pilot_proposal.md#timing-runner). Next: the
scientific validator and wheel/image qualification. Do not alter functioning historical dataframe runner
unnecessarily. Separate setup, timed phase and correctness. Check numerical
objective/convergence, accuracy and output equivalence; prevent faster
but lower-quality computations being called speedups.
Neither new family has timing authorization or a complete native runner;
previous full-campaign time estimates are provisional.

### Verification and local source control

At handoff, 33 targeted tests passed:
```bash
.venv/bin/python -m pytest tests/test_scientific_preparation.py \
  tests/test_serialization_preparation.py tests/test_performance_temporal.py \
  tests/test_dataframe_followup.py -q
```
No timed target benchmark ran in this handoff session. Tests are small
synthetic/reference/stub checks, not historical native package qualification.
Last committed HEAD observed `5747105` (Add longitudinal software
performance benchmarks and external analysis). Earlier grouped commit
attempt failed at read-only `.git/index.lock` in managed session. No
commit or push was performed. The worktree includes uncommitted files
from previous turns; preserve them. User previously asked for grouped
commits; handle when Git write access is restored in a normal terminal.
Inspect `git status --short`, existing staged work and `git diff --check`
first; avoid `git add -A`. Suggested groups:

1. Temporal analysis script, doc, test.
2. Release mechanism script/doc (and eventually PR evidence audit output).
3. Scientific/serialization proposal docs, config directories, cases,
   planners, validator, preparation tests, shared `package_panel.py`,
   `scripts/build-expansion-package-panel.py` and expansion calendar
   config directory.
4. Domain expansion, input inventory, README, handoff and cross-links.

Keep raw downloads, environments, private identity fields, results, and
credentials out of Git. No push unless explicitly requested. Large local
benchmark artifacts are ignored and must be preserved independently of Git.

## 5. Prioritized queue for the next agent

1. Owner runs runtime probe; inspect raw/summary and select runtime arm.
2. Stage-specific correctness gates, run expanded 1M; review results and
   decide additional matched core/size experiments.
3. Owner runs the JSON `runtime-probe`; finish scientific compatibility and validation; anchor
   pilot then dense monthly only once timing quality is established.
4. Prepare real dataset variants and audit PR evidence, retaining negative
   cases/limitations; integrate lagged development measures only with
   coverage and ancestry. Census currently covers pandas/sklearn 49 of
   50 months, not DuckDB/Polars/ClickHouse; missing is not zero.
5. In parallel, on its own machine: the [MacBook cohort](macbook_benchmarks.md) is
   timed; see the [results](macbook_results.md). Monthly dataframe trends come from two
   added hot-runtime stages; warmed-up monthly CSV reading is not timed.
6. Revisit generalization, dedicated/cloud hardware and other domains after
   local evidence, not before readiness. No optimization-suitability scoring
   at this time.
