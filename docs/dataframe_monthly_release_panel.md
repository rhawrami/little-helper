# Monthly version-selection plan, 2022–2026

**2026-12-21 — metadata inventory only; not an execution protocol.** The successful three-cohort qualification remains unchanged. This proposal increases temporal resolution to study the evolution of performance and compare rates of change around widespread AI programming-tool adoption, without treating dates alone as evidence of causal effects.

## Recommendation

Use all monthly midpoints rather than quarters for the main release inventory. Freeze the calendar before selecting versions or looking at their performance. A calendar sample is not a sample of arbitrary release events: it avoids weighting each project by how often its maintainers publish a release. Distinct environments are measured once per workload/repetition plan, not once per month that happens to contain an unchanged version. Map the same estimate back to multiple calendar dates, explicitly marking those as repeated/discrete steps rather than independent observations.

### Selection rule

1. Exact halfway instant of each UTC calendar month (January has a midpoint on the 16th at noon; a 30-day month has its midpoint on the 16th at midnight). This is fixed, not chosen after seeing a release.
2. Select the highest stable final/post-release version whose non-yanked surviving public PyPI distribution was uploaded strictly before the cutoff. Exclude pre-releases, dev builds, and DuckDB's historic placeholder `0.0.0`. A low-version maintenance upload does not supplant a higher mainline release.
3. Separately screen the selected version for the current fixed CPython 3.11.16, glibc x86-64 target. Check that the wheel existed before the cutoff and file-level Requires-Python permits the interpreter. For split Polars Python wheels, retain a matching runtime-32 wheel candidate as well and verify the actual requirement during lock acquisition.
4. Do not substitute an earlier version for a selected version with no compatible artifact. Preserve explicit missing cells and artifact/requirement/API failure reasons. If release artifacts differ across cutoffs for the same version, treat the exact artifact identity separately. In this inventory, all repeated candidate releases use the same artifact hashes.
5. Link to the published release's source-tag candidates. Neither tags alone nor file timestamps attest the wheel build commit, and the inventory is not a complete historical yanking/deletion log. Current yanking state is a retrospective restriction, not proof a version was absent at its original cutoff. Retain the full release census for sensitivity analyses.

Sources: the archived 2026-12-20 [PyPI pandas](https://pypi.org/project/pandas/), [Polars](https://pypi.org/project/polars/), [DuckDB](https://pypi.org/project/duckdb/) and runtime JSON project histories, [PyPI JSON API](https://docs.pypi.org/api/json/), [file yanking specification](https://packaging.python.org/en/latest/specifications/file-yanking/), and archived official repository tag references, with input hashes recorded in the generated panel. The exact midpoint rule differs from fixed 15th at 00 UTC for nine of 180 selections, all Polars; total counts are unchanged. This rule is selected independently of performance, not optimized for any observed outcome.

## Actual inventory counts

| Project | Calendar months | Distinct selected versions | Months with CP311 wheel candidates | Distinct CP311 candidate versions |
|---|---:|---:|---:|---:|
| pandas | 60 | 33 | 51 | 28 |
| Polars | 60 | 60 | 60 | 60 |
| DuckDB | 60 | 38 | 50 | 31 |
| Total | 180 | 131 | 161 | 119 |

All 131 versions have source-tag candidates. All 108 distinct versions selected over the **balanced November 2022–December 2026 period** have a CP311 wheel candidate by each cutoff, covering 150 project-months. Selection does not establish runtime compatibility: per-version dependency METADATA, independent correctness, and explicit adapter eligibility are still needed. The earlier planned annual and pilot releases remain untouched; seven of the nine pilot versions occur in this monthly inventory, and Polars 0.15.9 and 1.18.0 remain supplementary (they were selected at late-December cutoffs rather than exact monthly midpoints).

In 2025–2026 alone there are 72 calendar cells and 55 distinct releases (13 pandas, 24 Polars, 18 DuckDB), all with candidate wheels. Repeated months are particularly common for pandas (2.2.3 covers eight consecutive midpoints). Polars publishes a different sampled version every month. A quarterly approach would miss many of these changes.

| Calendar design | Calendar cells | Distinct versions | Distinct CP311 candidates |
|---|---:|---:|---:|
| Monthly Jan 2022–Dec 2026 | 180 | 131 | 119 |
| Monthly Nov 2022–Dec 2026 (balanced) | 150 | 108 | 108 |
| Quarterly (midpoint of middle month), 2022–2026 | 60 | 57 | 51 |
| Quarterly 2022–2024, monthly 2025–2026 | 108 | 88 | 82 |
| Monthly 2025–2026 alone | 72 | 55 | 55 |

The primary suggestion is a balanced CP311 panel from November 2022, with an early-2022 extension tracked separately.

## Compatibility and earlier baseline

[Python 3.11 was released in October 2022](https://www.python.org/downloads/release/python-3110/). Nine early pandas month cells and ten early DuckDB cells lack cutoff-eligible CP311 wheels; all Polars month cells have candidates. Eighteen of those nineteen missing cells have CPython 3.10 x86-64 manylinux wheel candidates (static tag and declared interpreter requirement check); DuckDB 0.3.1 in January 2022 does not. [pandas 3.0 requires Python 3.11 or newer](https://pandas.pydata.org/docs/whatsnew/v3.0.0.html#increased-minimum-version-for-python), so moving the entire contemporary version panel to 3.10 is not a solution. For earlier pre-AI baseline work, build and qualify an explicit older-interpreter cohort with overlapped releases/benchmarks under both runtimes and compatible fixed dependency locks. Report the cohorts separately; do not splice their timings as if only the package changed. No automatic source builds or retroactive substitution of wheels uploaded after the chosen date.

A few months before widespread adoption is a weak baseline for temporal rate-of-progress comparisons. Expand further back where compatible package history exists, especially for mature pandas. Calendar changes may reflect major rewrites, releases, dependency transitions, architecture, contributors, or work started years earlier. Link releases to the underlying development activity and note lagged effects rather than calling any single date a treatment. With only three projects and potentially repeated monthly release estimates, do not claim a causal AI coefficient from a simple pre/post regression. Use descriptive per-workload trajectories, release-event analysis, fixed calendar weighting and separately label feature additions vs comparable workloads.

## Practical execution order

Keep the full monthly inventory even if the full matrix is expensive. On the balanced 108-version panel, a first pass of three existing representative workloads × six randomized blocks is 1,944 individual timings before additional A/A anchors, compared with 12 workloads × ten blocks = 12,960 timings before anchors. At the initial qualification's observed 2.32 seconds per worker end-to-end, the small sentinel pass is roughly 75 minutes of workstation time before anchors, environment setup, and compatibility failures; only a rough scaling estimate on the same 1M-row fixture, not a prediction for 5M full workloads. Time the real validation/build stages separately. The 2025–2026 subset alone requires 990 sentinel timings before anchors. Optimize the existing measurement pipeline and establish repeatability before expanding full timed cases; avoid choosing extra versions based on preliminary effect sizes.

The existing adapter supports nine exact releases, not all versions in the inventory. Before new campaigns, acquire per-version dependency metadata, pin dependency cohorts, and validate canonical outputs across every eligible adapter; maintain the strict measured-output contract. Keep the existing pandas/NumPy bridge and add any required overlaps, including string representation or dependency transitions, as separate sensitivity tracks. Pre-register the release matrix and workload coverage before timing, while permitting a separate diagnostic effort focusing on verified changepoints. Existing pilot results and protocol digest are unchanged.

## Reproduce and inspect

Metadata-only artifacts in `config/benchmarks/dataframe-releases/monthly-panel/`:

- `monthly_versions.csv`: complete 60-row calendar with the three versions and eligibility status in each month.
- `unique_versions.csv`: deduplicated 131-version inventory with selected months and source tags.
- `monthly_release_panel.json`: long-form 180-row panel and deduplicated version inventory with exact candidate artifact URLs, upload timestamps, hashes, source-tag candidates and raw-source provenance.

Reproduce into a new directory:

```bash
uv run python -m little_helper.performance.monthly_panel \
  --metadata-dir data/benchmark-local/release-metadata/2026-12-20 \
  --output /tmp/dataframe-monthly-panel
```

Twenty-one targeted non-benchmark infrastructure tests pass, including the exact calendar, candidate cutoff and deduplication checks. No extra wheels downloaded, environments built, or benchmarks run in this phase.
