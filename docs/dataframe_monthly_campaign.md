# Balanced monthly sentinel campaign: execution handoff

**2026-12-21 — fully acquired and staged, not container-built or runtime-qualified.** The approved scope is monthly midpoints November 2022 through December 2026. The complete earlier qualification remains immutable and must not be pooled as if the same adapter revision had been measured.

## Frozen design

- 150 project-month cells, 108 unique releases: 27 pandas, 50 Polars, 31 DuckDB.
- One million rows; CSV read (warm), high-cardinality group-by (resident), sales report (warm). Exactly the three initial sentinel cases and the same canonical Arrow output contract.
- Six randomized complete blocks, 1,944 distinct-release observations and 54 latest-release A/A observations, **1,998 total**. Repeated monthly versions are measured once per block and linked to all corresponding midpoint dates in the schedule.
- CPU 0, one worker at a time, rootless Podman, fixed CPython 3.11.16 / base image / dependency cohorts, 12 GiB limit, zero swap, fixed process affinity, no network and read-only inputs. Host swap-page snapshots now recorded before and after each worker as a diagnostic, not a claim of phase-scoped host activity.
- Separate immutable configuration: `config/benchmarks/dataframe-monthly/{protocol.json,release_grid.json,wheel-lock-candidates.json}`. Protocol digest:
  `784269bb58279e905d754910280e3d5a5d8dab870e4c64d85cbe72d6daf8d1f4`.
  The protocol binds the exact grid and wheel lock digests. The older nine-release protocol and observations were not modified.

## What is ready

1. All 130 unique wheels (2.54 GiB) for 108 target environments and pinned support packages were acquired and verified against exact published file SHA-256/sizes, internal RECORD, METADATA identities and declared dependency requirements. A transient HTTPS interruption was retried; final acquisition succeeded without changing artifact hashes or accepting corrupt files.
2. Exact API profiles generated from the actual wheels' statically inspected Python source/type stubs, with source wheel hashes embedded. Polars has four distinct API profiles for reader schema/delimiter/date arguments, group-by and sorting; DuckDB 0.6.x uses `con.query`, later versions use `con.sql`, all use relation `to_arrow_table`. pandas follows common native APIs with the existing NumPy cohorts. Two existing non-monthly Polars pilot versions remain in the source adapter allowlist.
3. All 245 staged context files verified. The build backend copies only each environment's hashed wheels into a minimal temporary build context and reuses provenance-matching existing images when retrying partial builds. It uses the existing dedicated rootless store and already-pulled base, never the user's default container store.
4. Existing fixture manifests and file hashes reverified. Previous raw qualification run digest remains `901632af3589fc6dbcc5eb8cd451b34a439d83707da7dc13831a73e82a2e8414`.
5. Twenty-three targeted metadata, adapter, scheduling and safety tests pass; generated configuration reproduced byte-for-byte. No additional timed workload has been executed.

Local artifacts (`data/benchmark-local/dataframe-v1/`, ignored by Git):

- `monthly-artifacts/wheels/`, `monthly-artifacts/verified-wheels.json` (SHA-256 `837ae2c3b813d232feb1785d3b64814f9dd154a12a5f10583c35bf8d15c6e533`).
- `image-context-monthly/` (context manifest SHA-256 `f5ce7adde79b71abde96667a71718a563bb139f375c44c956f9b5880177ec51f`).

## Run from normal desktop terminal

```bash
bash scripts/run-dataframe-monthly.sh --execute
```

The managed session cannot initialize rootless Podman; the user terminal worked for qualification. This single explicitly authorized command carries out:

1. 108 offline container builds; may take tens of minutes and consume tens of GiB in the dedicated store (currently hundreds of GiB free on the filesystem).
2. 324 tiny correctness checks across all 108 versions.
3. 324 full 1M-row correctness checks. Full untimed validation immediately before the first timing campaign also serves as runtime code/page preconditioning, although this cannot guarantee all code pages remain warm across 108 environments.
4. Strict host readiness (up to six ten-second checks, no relaxation) and, only with both valid reports, the 1,998 timing observations.

The wrapper fails closed on any build, correctness, protocol-digest or readiness failure. A successful partial image build can be retried via the same command; if a correctness report is incomplete or failed, preserve and inspect it rather than overwrite. Successful reports may be reused if a start subsequently fails readiness; actual validation hashes and the current context must still match. If a campaign output directory already exists, stop rather than append to or overwrite it.

The **~77 minute timing estimate** comes from the earlier single-core 2.32 s/observation average worker/campaign cost, including the 54 A/A anchors. Actual rates may differ across releases. Initial image builds plus both untimed validation passes add separate time; based on prior small validation, expect on the order of 12–15 minutes for validations alone, with image build time not yet measured for this larger cohort. Schedule at least two hours on the first launch, possibly longer if builds or compatibility issues arise. The user terminal must remain open and the workstation relatively idle during measurement; no automatic power policy or system configuration changes.

## Expected result locations

- `images-monthly.json`
- `validate-monthly-tiny/validation.json`
- `validate-monthly-1m/validation.json`
- `monthly-run-01/{manifest.json,runs.jsonl,summary.json}`

Static API profiles and successful wheel verification do **not** prove native runtime compatibility across all 108 historical versions. The two validation gates are required. No claim of measurement equivalence or AI-specific causality is justified until the completed monthly observations and controls are inspected. Sampled phase-only RSS and PMU counters remain pending. The 12-case/5M and multicore panels remain separate future work.
