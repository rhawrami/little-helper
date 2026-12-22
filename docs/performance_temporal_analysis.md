# Temporal improvement and convergence — 2026-12-21

This follow-up separates three kinds of evidence: controlled local release
measurements, source-audited external archive candidates, and development
activity. The aim is to measure changing software performance, not to
identify the proportion attributable to AI.

## Reproduce

```bash
POLARS_MAX_THREADS=4 .venv/bin/python scripts/analyze-performance-temporal.py
.venv/bin/python -m pytest tests/test_performance_temporal.py tests/test_external_analysis.py tests/test_dataframe_followup.py -q
```

No target library benchmarks run. The script revalidates all 1,998 original
local observations against the raw digest, expected outputs, schedule,
affinity and cache conditions. Outputs are Parquet and summary JSON in
`data/derived/performance-temporal/`. Upstream derived archives must exist
(see [external analysis](performance_external_analysis_2026-12-21.md)).
The script does not overwrite raw data. Twelve targeted tests passed (including the unchanged dataframe follow-up tests).

## 1. Local controlled campaign

For adjacent **distinct selected monthly versions**, calculate the six
paired-block log-ratios from the existing analysis. A threshold of 1.20
means a speedup >= 1.20 or <= 1/1.20 (symmetric in log space); it is not
symmetric in percentage latency change. Report the denominator of
case-transitions (three cases per release transition), both directions,
CPU agreement at the same magnitude, and cases whose entire unadjusted
95% paired interval exceeds the threshold. Threshold sensitivity: 1.10,
1.20, 1.30. Months that reuse the same version are not additional trials.
A transition is assigned to the month the version was first selected,
not the date its underlying improvement was developed.

At the 1.20 threshold:

| Library | 2023 + / − / total | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|
| pandas | 1 / 0 / 27 | 0 / 1 / 12 | 1 / 0 / 12 | 3 / 1 / 24 |
| Polars | 1 / 0 / 36 | 0 / 1 / 36 | 0 / 0 / 36 | 1 / 1 / 36 |
| DuckDB | 0 / 2 / 15 | 1 / 0 / 21 | 1 / 0 / 24 | 0 / 0 / 27 |

Of 2026's four improvement candidates, only one (pandas) clears the
interval threshold; three also clear the CPU threshold. Zero of nine
same-version A/A controls clear 1.20 by point estimate and one clears 1.10.
This is a small precision diagnostic, not a calibrated false-discovery
rate; controls only cover the newest versions. Neither workload nor
successive transition is statistically independent, and intervals are
not multiplicity adjusted. Calendar 2022 is partial and December 2026
ends at the 15th. Transition counts depend on release cadence and
can hide improvements reversed between monthly selections.

The annual fixed-basket speedup results remain:

| Library | Dec 2024 → Dec 2025 | Dec 2025 → Dec 2026 |
|---|---:|---:|
| pandas | 1.125× | 1.435× |
| Polars | 1.008× | 1.118× |
| DuckDB | 1.142× | 1.038× |
| Equal library/case basket | 1.090× | 1.185× |

Aggregate 2026 CPU speedup is 1.161×, versus 1.088× in 2025. These are
speed factors (18.5% more throughput at equal work, not 18.5% less time).
All are based on three sentinel workflows, not general library performance.

### Convergence (absolute and signed)

For each month and case compute median wall time A / median wall time B.
Geometric mean of the ratios is signed in log space (direction of lead);
geometric mean of max(r,1/r) measures absolute gap and prevents cancellation
when different libraries win different workloads. Each case receives equal
weight, same 1M fixture and verified output semantics; all absolute gaps
are >= 1. This is a descriptive ratio of case medians, not a paired block
interval or a measure of all three libraries' capabilities.

| Pair | Nov 2022 | Dec 2024 | Dec 2025 | Dec 2026 |
|---|---:|---:|---:|---:|
| pandas–DuckDB | 1.85× | 1.70× | 1.76× | 1.31× |
| pandas–Polars | 1.99× | 2.22× | 1.95× | 1.68× |
| DuckDB–Polars | 2.16× | 1.40× | 1.41× | 1.39× |

Pandas appears to be catching up in this particular basket, especially
in 2026. Need the larger case panel and separately conditioned runtime
arms before extrapolating. Different defaults, Python adapter paths,
physical materialization and I/O may affect absolute differences.

Tables: `local_monthly_panel`, `local_adjacent_effects`,
`local_transition_rates`, `local_aa_thresholds`, `local_period_index`,
`local_convergence`.

## 2. ClickHouse archive: year rates and transition changes

54 eligible release records yield 43 monotonically increasing sampled
semantic versions. Do not count later patches to older release branches
as forward transitions. Choose the highest sampled semantic version
released by December 21 each year; dates are release dates, not timestamps
of benchmark runs. Annualize the endpoint ratio by 365.2425/elapsed days.
No imputation to December 21; first-to-last dates reported per interval.

| Ending year | Equal-query hot | Equal-dataset hot | Equal-query first | Equal-dataset first |
|---|---:|---:|---:|---:|
| 2023 | 1.52× | 1.56× | 1.24× | 1.32× |
| 2024 | 1.27× | 1.16× | 1.27× | 1.18× |
| 2025 | 1.81× | 1.47× | 1.44× | 1.27× |
| 2026 | 2.14× | 1.45× | 1.88× | 1.37× |

Equal-query improvement accelerates notably; equal-dataset hot is
roughly flat in 2025–26, though both are well above 2024. First and hot
arms remain separate. Also count improvements and regressions across
208 fixed query IDs for each distinct forward sampled version at the same
three thresholds; there is no paired repeat confidence interval or event
independence. The underlying archive's run authenticity, actual fixture
equality, machine identity and historical settings have not been verified,
so these are candidate observations, not controlled evidence on exact
hardware.

Tables: `clickhouse_monotone_releases`, `clickhouse_period_rates`,
`clickhouse_transition_rates`.

## 3. pandas ASV: symmetrical change candidates with exposure

Use legacy calendar-2025 observations and current calendar-2026
observations; these time selections exclude double-counting overlapping
commits and avoid chaining archive levels. Exact benchmark definition
hash, name and parameter tuple; verified seconds only; fixed case coverage
over each calendar-year recorded environment/break stratum (>=20 commits).
No cross-stratum or cross-year windows. Commits are ordered by commit date
and SHA, not necessarily ancestry or measurement order. An eligible
candidate window contains 5 pre, 5 post and 5 persistence measurements.
All three windows must have max/min <=1.25. Improvement or regression
must clear the symmetric threshold both in post and persistence medians.
Report direction at thresholds 1.20, 1.30, 1.50; collapse consecutive
flagged windows within each case/stratum to candidate episodes. These
overlapping windows and correlated parameterizations are not independent
events; the episode SHA is an anchor, not evidence of the responsible
commit or PR. Hardware and timing procedures remain incompletely recorded.

Primary workload-matched basket (same 2,348 cases, 197 benchmark names);
strict sensitivity additionally matches recorded environment and break
signature. Rates in output include all eligible windows per case, with
equal parameter weights inside equal-weight benchmark names, plus pooled
stable-window rates and raw denominators. The two choices are not the
same estimand; conditioning on stability may select different workloads
or calendar periods.

At 1.30:

| Match | Year | Strata | Windows | Stable windows | + candidates | − candidates |
|---|---:|---:|---:|---:|---:|---:|
| Workload only | 2025 | 14 | 1,435,680 | 1,332,919 | 58 | 48 |
| Workload only | 2026 | 36 | 5,787,214 | 1,689,402 | 299 | 44 |
| Workload + environment | 2025 | 1 | 129,140 | 114,315 | 0 | 0 |
| Workload + environment | 2026 | 1 | 72,788 | 65,823 | 0 | 0 |

The pooled improvement fraction conditional on stable windows is 4.35
vs 17.70 per 100k, but the equal-benchmark improvement fraction per all
eligible windows is 10.62 vs 2.15 per 100k. The pooled stable-window
selection is very different in both years (93% vs 29% of all windows),
and the strict match spans just one environment, with no large persistent
changes detected. Thus the public ASV data **do not establish an
acceleration**; the result is sensitive to exposure and environment.
Missing strict matches are a coverage problem, not evidence that no
improvements occurred. 2025 coverage is not a full census of commits.
Before interpreting event incidence, measure or recover calibrated
run-level noise and verify candidate commit ancestry/diffs. Do not count
performance changes by PR title alone.

The complete (not year-matched) candidate table also joins the existing
current archive commit titles and PR identifiers on exact SHA: 414
2026 episode anchors (34 unique SHAs) have metadata; 473 2025 anchors
(28 unique SHAs) do not. These include cases outside the matched basket
and are not comparable event counts or evidence that the anchor PR
caused a change.

Tables: `pandas_window_case_exposure`, `pandas_window_coverage`,
`pandas_window_episode_candidates`, `pandas_matched_year_rates`.

## 4. Development measures

Join controlled performance to the existing published census monthly
aggregates (retain missing values) by project and exact month; the
selected-version performance is a stock, while author-visible AI markers
and commits are flows. Census coverage among 50 monthly cutoffs:
pandas and scikit-learn 49 each (ends November 2026); DuckDB, Polars and
ClickHouse absent. No zero-filling, no association estimate for these
missing projects, and no inference from visible AI trailers to total AI
use. The merged table repeats monthly development counts across case
rows; deduplicate project-month before summation. Calendar-month activity
does not necessarily precede that month's midpoint release; for actual
integration, use pre-release intervals from the prior selected release
to the current one and commit ancestry, or prespecified lagged windows.
Do not correlate persistent index levels with trending code activity
and present that as an AI effect.

Tables: `development_month_coverage` and
`local_performance_development_panel`.

Next acquisition: use existing census methodology for the three missing
repositories, with exact repository identity, default branch, immutable
commit snapshot, source/test/docs changes, commit counts, PR volume,
observable AI attribution, and missingness. Link candidates to PR/commit
metadata after verifying actual ancestry and timing, with a matched
noncandidate sample. Visible attribution is a lower-bound proxy.

## 5. Execution gate

The two runtime-probe correctness checks are valid and the twelve
follow-up images already exist. No timed runtime-probe run is present.
The dedicated Podman configuration still fails in the managed session:
`chmod /run/user/1000/libpod: read-only file system`. Do not loosen gates
or change affinity, cache or frozen protocol. Run in the usual desktop
terminal, with background work stopped:

```bash
bash scripts/run-dataframe-followup.sh --execute runtime-probe
uv run lh bench dataframe-summary data/benchmark-local/dataframe-v1/followup-runtime-probe-run-01
```

Est. 17–20 minutes from prior observation rate. Select the expanded arm
only after reviewing this probe's diagnostics and confirming all 432
observations are valid. No subsequent timings were started.
