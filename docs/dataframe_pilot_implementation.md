# Dataframe pilot: implementation and qualification handoff

**2026-12-20 — prepared, not qualified; no new timed benchmarks run.** This implements the proposed [dataframe protocol](dataframe_benchmark_design.md) without authorizing timing. The earlier feasibility experiments are separate.

**Build update (2026-12-20):** the user successfully built all ten environments in a regular desktop terminal. The resulting `images.json` reports rootless Podman 5.8.9, cgroup v2, and the expected dedicated storage. Offline verification confirmed all 33 context files, worker code hashes, exact environment pins, base image digest, and all ten local image manifests/configuration hashes, IDs, tags, platform, entrypoint and provenance labels. This is build/provenance verification, not a live runtime check or correctness result. The managed session still cannot invoke Podman (read-only `/run/user/1000/libpod`), so use the correctness-only commands below in the ordinary terminal. No timings have been taken.

## First correctness attempt and revised CPU binding

The first tiny qualification failed uniformly before worker startup (Podman exit 125): crun reported that `cpuset` was not available in the user cgroup. All six workers were cleaned up, with no target computations or timings. The host hierarchy exposed `cpu io memory pids` in the user subtree, but not `cpuset`.

The revised protocol explicitly selects `process-affinity` for this pilot. Before any target imports, the worker calls Linux `sched_setaffinity` on itself. Native threads inherit that mask. Verify the main thread's mask and all currently live threads during startup and immediately before/after each workload, outside the timed boundary. Keep the cgroup memory, swap, PID, and no-CPU-quota checks unchanged. This is not the same as a cgroup-enforced CPU fence: a thread could change its own affinity transiently between checks. Use an explicitly selected `cgroup-cpuset` policy on future appropriately delegated hosts, and do not combine different binding policies in a campaign. No changes to system-wide cgroup delegation are required.

The original images and failed report are preserved. The revised staged context differs only in the two worker/metrics files; the base and wheel pins are unchanged. Build revised images from the existing base, then run tiny qualification again in a normal user terminal:

```bash
ROOT=data/benchmark-local/dataframe-v1
uv run lh bench dataframe-build-images \
  --context "$ROOT/image-context-affinity" --output "$ROOT/images-affinity.json"
uv run lh bench dataframe-validate \
  --context "$ROOT/image-context-affinity" --images "$ROOT/images-affinity.json" \
  --fixture "$ROOT/fixture-tiny" --stage qualification --tiny \
  --output "$ROOT/validate-qualification-tiny-affinity"
```

The backend now includes the stderr tail for startup failures and stops a correctness campaign on infrastructure failure instead of repeating it for every environment. Seventeen targeted tests pass, including the no-delegated-cpuset policy and strict remaining resource checks. Runtime validation of the revised images is pending.

## Second correctness attempt: runtime qualified, one adapter setup error

The revised process-affinity containers started successfully. All six endpoint environments verified the pinned package metadata, 12 GiB cgroup cap, zero swap, 256 PID limit, no CPU quota, CPU 0 affinity and scoped cache probe. Fifteen of eighteen sentinel cases matched the independent SQLite output hashes, including both pandas and Polars endpoints and latest DuckDB. The only three failures were DuckDB 0.6.1 rejecting the setup literal `10GiB` before executing any case. Its parser accepts byte units, so the revised adapter sets the exact same `10737418240B` budget in every DuckDB version. The independent 12 GiB cgroup limit is unchanged. Eighteen targeted tests pass, including a stubbed check of the exact SQL setting across all three versions. The new image context changes only the adapter source; all former images and validation reports are retained.

Run the revised build and qualification in the local desktop terminal:

```bash
ROOT=data/benchmark-local/dataframe-v1
uv run lh bench dataframe-build-images \
  --context "$ROOT/image-context-memoryfix" --output "$ROOT/images-memoryfix.json" &&
uv run lh bench dataframe-validate \
  --context "$ROOT/image-context-memoryfix" --images "$ROOT/images-memoryfix.json" \
  --fixture "$ROOT/fixture-tiny" --stage qualification --tiny \
  --output "$ROOT/validate-qualification-tiny-memoryfix"
```

After successful sentinel checks, validate all twelve cases for all nine versions using the tiny fixture (stage `pilot`, flag `--tiny`) before moving to larger fixtures. No timed runs are authorized.

## Third correctness attempt: shared DuckDB Arrow API

The exact-byte memory setting works. Again 15 of 18 cases matched; all resource and cache checks passed. DuckDB 0.6.1 now fails at result export because its relation lacks `fetch_arrow_table` (that method belongs to its connection). Inspection of the exact published wheel stubs for 0.6.1 and 1.1.3 and relation source for 2.0.1 confirms the shared relation-level `to_arrow_table()` method. The adapter now calls that same materializing API for all three releases; the older `con.query` entry point and newer `con.sql` remain explicit. No fallback or change to result semantics is introduced. Nineteen targeted static/stubbed tests pass; runtime confirmation is still needed.

Use the newly staged version (only adapter source changed) in a normal desktop terminal:

```bash
ROOT=data/benchmark-local/dataframe-v1
uv run lh bench dataframe-build-images \
  --context "$ROOT/image-context-arrowfix" --output "$ROOT/images-arrowfix.json" &&
uv run lh bench dataframe-validate \
  --context "$ROOT/image-context-arrowfix" --images "$ROOT/images-arrowfix.json" \
  --fixture "$ROOT/fixture-tiny" --stage qualification --tiny \
  --output "$ROOT/validate-qualification-tiny-arrowfix"
```

If valid, run the full nine-release tiny pilot correctness matrix with the same images (stage `pilot`, flag `--tiny`, distinct output directory). All prior reports remain unmodified. No performance runs are authorized.

## Fourth correctness attempt: tiny qualification passed

All 18 correctness cases across six endpoint environments passed using the Arrow API fix. The report at `data/benchmark-local/dataframe-v1/validate-qualification-tiny-arrowfix/validation.json` was rechecked against the current protocol, image manifest, context, worker source, exact installed pins, fixture manifest, expected cells and resource/cache gates. Every worker exited normally and was cleaned up. All six scoped cache probes succeeded and CPU affinity was CPU 0. Report SHA-256: `7fe9f0d597b3c7d3a2778809d54aa708154c86d9fe368dc342bb651d7c7ea691`.

Next, use the same built images for the full 108-cell tiny correctness matrix, and if that passes run the 18-cell qualification on the 1M-row fixture. No rebuild needed, no timings authorized. From a normal desktop terminal:

```bash
ROOT=data/benchmark-local/dataframe-v1
uv run lh bench dataframe-validate \
  --context "$ROOT/image-context-arrowfix" --images "$ROOT/images-arrowfix.json" \
  --fixture "$ROOT/fixture-tiny" --stage pilot --tiny \
  --output "$ROOT/validate-pilot-tiny-arrowfix" &&
uv run lh bench dataframe-validate \
  --context "$ROOT/image-context-arrowfix" --images "$ROOT/images-arrowfix.json" \
  --fixture "$ROOT/fixture-1m" --stage qualification \
  --output "$ROOT/validate-qualification-1m-arrowfix"
```

The 5M full pilot correctness stage and multicore correctness remain separate later gates.

## Full tiny matrix and 1M qualification: validated

On 2026-12-20 the user completed the full nine-release, twelve-case tiny matrix (108/108 valid) and the 1M-row six-endpoint qualification (18/18 valid), using the unchanged Arrow-fix images. Including the original successful tiny qualification, 144/144 correctness checks passed. Independently rechecked the protocol, context, installed pins, expected rows and exact result hashes, cleanup, resource caps, live thread masks and cache probes. All 21 workers across the three reports passed their scoped cache probes. Report SHA-256 values:

- `validate-pilot-tiny-arrowfix/validation.json`: `434c9dffb1cf8121b430567ed7ddc269478bed83347e721a0655d7cbb292cb29`
- `validate-qualification-1m-arrowfix/validation.json`: `d7bb80907c4b67be585fb97a0963cdf10b90669a0529f98e0e738073afdd2a41`

The first timing qualification is now correctness-eligible, with 162 planned independent workers (six randomized blocks, three workloads, six endpoint environments and three duplicate latest-version A/A anchors per workload per block). Its protocol SHA-256 is `12a513ef3fa646db4db408bb4632688215ea59548f29f383eb0cf91065e5fbd6`. The current host-readiness sample did **not** pass because host swap activity occurred during the ten-second observation. At inspection the desktop had roughly 6.4 GiB of zram swap occupied and 17.6 GiB of available memory; CPU 0 and SMT sibling 8 are the pinned-core group, governor powersave via amd-pstate-epp. Occupied swap alone does not prove active swapping, but the observed counter change disqualifies this particular window. No settings changed. User should close unused heavy applications and allow the machine to settle, then rerun the readiness diagnostic. Timing requires explicit authorization and rechecks the same readiness gate. Do not turn off swap or change the power policy automatically.

Untimed readiness diagnostic (run from a normal terminal):

```bash
uv run python -c 'from little_helper.performance.df_backend import check_readiness; import json; print(json.dumps(check_readiness([0]), indent=2))'
```

The main 5M and multicore validation stages remain unexecuted.

## 2026-12-21: bounded readiness retries

The approved first timing launch stopped before creating a campaign directory because a ten-second host swap-activity check failed. Earlier two read-only diagnostics found one page-in followed by a swap-free window (22.22 GiB available, CPU 0 busy 2.18%, sibling 8 busy 0.41%). The host runner now allows up to six consecutive ten-second preflight attempts, logs every attempt with swap deltas, core/sibling utilization and available RAM, and starts only after the original strict gate passes: zero pages swapped in/out, at most 5% busy on each selected core and sibling, at least 16 GiB available. No thresholds, protocol digest, images or correctness reports changed; the successful campaign manifest retains the preceding failed attempts. Twenty targeted tests pass, including a simulated swap-activity failure followed by a successful retry. No timing occurred during this failed launch.

## Implemented and checked

| Item | Status |
|---|---|
| Release and dependency candidates | 15 historical cells in the census; nine selected pilot releases (2022, 2024 and latest cutoff in 2026) plus one pandas/NumPy bridge. |
| Actual artifacts | 17 unique published Python wheels acquired; archive SHA-256, size, safe paths, internal RECORD hashes and dependency METADATA verified against pinned requirements. No target library installed into the development or generator environment in this step. |
| Base image | Linux/amd64 official Python 3.11.16 slim Bookworm index, platform manifest and config digests verified; pinned by platform digest. Image pulled and built in the user terminal; base config ID matches the pinned registry record. |
| Data | Three immutable synthetic fixtures, each 13 hashed data files; CSV and Parquet share logical rows. Seed 24301, SplitMix64 generator, integer cents, ten shards and dimension CSV. Independent SQLite reference queries and canonical Arrow result hashes for all twelve cases. |
| Workload code | Version-explicit Python adapters for the nine releases and bridge; no alternate native-language APIs. Static inspection of wheel sources/stubs; correctness in target runtimes is still unverified. |
| Offline builds | Ten environments built from exact offline wheel locks, pinned base, worker code and context hash. Local image manifests/configs checked. Each install uses hashed local wheels only. |
| Cache | Host-only file-scoped eviction and prewarming verified using a dedicated temporary file on the fixture filesystem (cold 0/512 resident pages, warm 512/512). No global cache drop. Must repeat qualification in actual containers. |
| Measurements | Phase wall time, process user/system CPU, faults, context switches, I/O, baseline/peak RSS and cgroup resource accounting implemented; unavailable values remain null. Phase sampled RSS and PMU counters are not yet implemented/qualified. |
| Orchestration | Separate acquisition/build/validation/timing commands, validated input and code hashes, randomized stages, per-worker isolation and readiness gate, output/status logging and paired-ratio analysis. |
| Tests | 19 targeted generator, static plan, acquisition, isolation, affinity, adapter, timing-gate and synthetic summary tests passed. No tests running legacy timed workers executed. |

## Local artifact inventory

All large artifacts are deliberately ignored by Git under `data/benchmark-local/dataframe-v1/`. Keep the manifests and exact hashes with any eventual campaign.

| Path | Purpose |
|---|---|
| `wheels/`, `verified-wheels.json` | Content-verified published wheels and metadata report |
| `generator-env/` | Independent Python 3.11.16 generator with NumPy 1.26.4 and PyArrow 18.1.0 only |
| `fixture-tiny/` | 1,000 fact rows; fast correctness preflight |
| `fixture-1m/` | 1M fact rows; qualification dataset |
| `fixture-5m/` | 5M fact rows; main pilot dataset |
| `image-context/` | Current verified offline build context (wheels hardlinked when possible) |
| `podman-home/` | Dedicated rootless storage/config/cache, isolated from ordinary user containers |
| `preparation-report.json` | Manifest digests and explicit unqualified status |

Every fixture manifest contains realized selectivity, per-file sizes and digests, reference SQL, canonical expected results, generator test vectors and generator/contract source hashes. Tiny CSV and Parquet were independently read using the generator's PyArrow and checked against the reference. The actual 1M and 5M fixtures were generated, including all independent reference calculations, and file hashes rechecked. No measured target computation took place.

## Blocking qualification issue

This managed execution session cannot initialize rootless Podman because creating the required user namespace fails (`newuidmap` / writing `uid_map`: operation not permitted). This does not establish that a regular desktop terminal has the same restriction. Do not work around it by running historical wheels directly on the desktop, weakening isolation, using privileged containers or turning off SELinux.

From the repo directory, in an ordinary user terminal, the following **build-only operation** was completed successfully; it is retained for reproducibility, not a command to repeat against the existing output. It pulls the pinned base image and constructs the offline environments; it does not run a workload or record benchmark measurements.

```bash
ROOT=data/benchmark-local/dataframe-v1
uv run lh bench dataframe-build-images \
  --context "$ROOT/image-context" --output "$ROOT/images.json" --pull-base
```

The backend checks rootless operation first, uses a clean environment and dedicated storage/config, and disables network during builds. The original correctness-only commands are retained below for historical provenance; they are superseded by the revised affinity commands above. They are not timing campaigns:

```bash
uv run lh bench dataframe-validate \
  --context "$ROOT/image-context" --images "$ROOT/images.json" \
  --fixture "$ROOT/fixture-tiny" --stage qualification --tiny \
  --output "$ROOT/validate-qualification-tiny"

uv run lh bench dataframe-validate \
  --context "$ROOT/image-context" --images "$ROOT/images.json" \
  --fixture "$ROOT/fixture-1m" --stage qualification \
  --output "$ROOT/validate-qualification-1m"
```

Qualification covers six endpoint environments and three sentinel cases. Before the main pilot, repeat correctness validation for the complete nine-environment/twelve-case stage using the tiny and 5M fixtures; multicore has its own validation. The bridge environment is staged for a later sensitivity study, not part of the primary schedule. A real adapter discrepancy, unsupported API, invalid cache state, cgroup limit failure, or missing image is a blocker to be investigated, not a very long latency or a zero.

## Technical boundaries

- Rootless worker containers, no network, read-only root, dropped capabilities, private cgroup namespace, restricted PID/memory/swap allocation and explicit worker CPU affinity (see revised policy above). Only the dedicated dataset (read-only) and worker scratch are bind-mounted. Inspect container configuration before starting; fail closed if unrelated mounts, proxy credentials or privileges appear. No host secrets, home directory, or container socket. Actual runtime configuration remains to be verified.
- Fresh process per observation. Native resident data setup outside timing; file scans and output materialization inside timing. Common canonical Arrow representation, with identical content/type/order requirements. Correctness digest comparison outside timing; do not conflate Arrow-export performance with native-frame performance.
- Cold state is **OS page-cache cold on the target input files**, not storage device cache cold. Prewarming/eviction and page-residency verification are outside timing, no global cache drop. Warm and cold series remain distinct.
- Peak RSS from process lifetime through phase end is not phase-only peak allocation. Record scope, setup baseline, fault and CPU deltas, actual affinity and cgroup limits; cgroup memory includes additional charges. Hardware counters and sampled phase peaks require an explicitly separate, qualified instrumentation pass.
- The `dataframe-run` command requires explicit execution flag, exact protocol SHA-256, and matching successful stage-level tiny/full correctness reports; code/context/image and fixture manifests are checked again. It has not been invoked for an actual campaign. Do not use the older feasibility `lh bench run` command for this pilot.

## Remaining tasks before timed qualification

1. Verify observed runtime versions, cgroup controllers, CPU affinity and mount isolation in the built images. Fix any API/dtype/engine issues discovered by untimed tiny and 1M correctness checks.
2. Verify cache conditioning when performed inside a real worker, including strict residency thresholds; confirm that startup/setup doesn't reread cold-case files. Verify usable host CPU topology, load, file I/O and temperatures, without changing system settings automatically.
3. Agree on what machine state is acceptable during the run. Keep desktop idle, use fixed physical-core placement and record governor and frequency/temperature; do not change the host or stop user applications automatically.
4. Review the correctness reports with the user and explicitly approve the **qualification timing campaign only**. Qualification estimates run duration, variability, A/A reproducibility, memory feasibility and instrumentation effects. Decide final main-pilot repetition count after reviewing those results.
5. Native materialization, null/skew/wide-data and real-data sensitivity, beyond-memory/spill, remote storage, dependency bridges, PMU counters and later cloud hardware are explicitly separate extensions. Do not imply broad enterprise representativeness or causal attribution to AI from this synthetic pilot.

No system packages/settings or services were modified; no privileged commands, target-runtime benchmark workers, cloud resources or new measured performance results were created in this preparation.
