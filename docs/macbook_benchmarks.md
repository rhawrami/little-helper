# MacBook Air M4 benchmark cohort

2026-12-23. Plan and brief for running the Phase 2 benchmarks on the owner's
MacBook Air M4 as a second, separate machine. **Nothing is built or timed on it
yet.** Read the [performance handoff](performance_handoff.md) first; its rules
apply here too.

## Why, and what it can show

- The research plan calls for a second hardware cohort ([section 6](performance_research_plan.md#6-hardware-and-configuration)).
  If a release is faster on both a Ryzen desktop and an Apple laptop, the gain is
  less likely to be an accident of one chip.
- It is current consumer hardware that many developers use. It is still one
  fanless laptop: it does not stand for consumer hardware in general, or for the
  servers much of this software runs on. The Ryzen 7 7700X is a consumer chip too.
- **Never pool or splice timings across the two machines.** Compute each
  release's change within a machine, then compare the changes. Absolute times and
  Mac-versus-Ryzen speed are not results of this study.

## Decision: ARM Linux first

Run the existing harness inside one ARM64 Linux virtual machine on the Mac. The
harness needs Linux (cgroups v2, `/proc`, CPU affinity, rootless Podman), and this
keeps the operating system family, C library, Python version and checks the same
as on the desktop. No x86 emulation (Rosetta or QEMU) for anything measured.

Native macOS is a possible later arm with its own runner and its own series. It is
closer to what a Mac user runs and covers more dataframe releases, but it has no
cgroup limits or CPU pinning. Do not start it without the owner's agreement.

### ARM wheels for the releases already selected

Checked offline on 2026-12-23 against the PyPI metadata saved on 2026-12-20/21:
CPython 3.11, and glibc 2.36 or older for Linux. File names and tags only; nothing
was downloaded or installed.

| Suite | Library | Releases | ARM Linux | Native macOS |
|---|---|---:|---:|---:|
| JSON | orjson | 36 | 36 | 36 |
| JSON | ujson | 12 | 12 | 12 |
| JSON | python-rapidjson | 15 | 15 | 10 |
| JSON | msgspec | 18 | 18 | 18 |
| Dataframe | pandas | 27 | 27 | 27 |
| Dataframe | Polars | 50 | 49 | 50 |
| Dataframe | DuckDB | 31 | 27 | 31 |

- Missing on ARM Linux: Polars 0.17.3; DuckDB 0.6.0, 0.6.1, 0.7.0 and 0.7.1.
  Record them as `environment_unavailable`. Do not substitute another release or
  build from source.
- DuckDB therefore starts at 0.8.0 on ARM Linux, not at November 2022. Compare
  DuckDB, and any pooled figure that includes it, across machines only over the
  months both machines have, and recompute the desktop figure for the same months.
- PyArrow 18.1.0, which every dataframe environment uses, was not in the saved
  metadata. Check it first.

## What to run

Same releases, workloads, inputs, block counts and seeds as the desktop.

| Order | Stage | Observations | Desktop status |
|---:|---|---:|---|
| 1 | JSON `runtime-probe` | 1,020 | Ready, not timed |
| 2 | JSON monthly, the arm chosen after reviewing the probes | 2,610 | Ready, not timed |
| 3 | Dataframe monthly sentinels | 1,908 of 1,998 | **Complete**, so this gives the first two-machine comparison |
| 4 | Dataframe `runtime-probe` | 396 of 432 | Ready, not timed |
| 5 | Dataframe expanded 1M, one arm | Count after the probe | Needs validation |

Lower counts exclude the five releases above. Observation counts, not times: the
desktop's 76 minutes for stage 3 says nothing reliable about the Mac. Use the same
arm on both machines, chosen without looking at which shows more improvement.

Not now: the 5M and four-core stages (the M4 mixes fast and slow cores, and macOS
decides which ones a VM uses) and scientific computing (not ready on any machine).
Cold-file cases stay unverified unless it is shown that macOS is not still caching
the VM's disk; clearing the cache inside the VM does not show that.

## Work for the Mac agent

### 1. Look before building

Record the Mac model, core counts, memory, free disk, macOS version, power mode and
VM software. The desktop's image store is 84 GB for all its campaigns, so report
the expected size and ask the owner if space is short. Then create one VM:

- ARM64 Linux with cgroups v2 and rootless Podman. Fix its CPU count, memory and
  disk, and record them.
- Keep the repository, `data/`, fixtures and images on the VM's own disk, not a
  folder shared with macOS. Run the harness from inside the VM.
- Leave macOS enough memory that neither side swaps.

### 2. Add ARM support without disturbing the desktop's evidence

The desktop's images and validation reports are tied to file hashes. Changing any
of these files invalidates them, so **do not edit**:

- In `src/little_helper/performance/`: `df_contract.py`, `df_adapters.py`,
  `df_adapter_profiles.py`, `df_cache.py`, `df_metrics.py`, `df_worker.py`,
  `df_dataset.py`, `serialization_cases.py`, `serialization_validate.py`,
  `serialization_worker.py`.
- Existing protocols, release grids, wheel locks and `base-image.json` under
  `config/benchmarks/`.

If one of them cannot work on ARM as it stands, stop and explain why. Put new ARM
records in `config/benchmarks/macbook-air-m4/`, and make x86-64 the default
wherever code learns about platforms. Known x86-64 assumptions:

| Where | What to handle |
|---|---|
| `releases.py` `wheel_rank`, `package_panel.py` `PLATFORMS` | Wheel choice accepts x86-64 only. Keep the selected versions; choose only the matching ARM file. |
| `lock_candidates.py`, `df_artifacts.py` | Dependency markers assume `platform_machine` is `x86_64`. |
| `df_backend.py` `stage_context`, `build_images`; `serialization_backend.py` `build` | `linux/amd64` is hard-coded. |
| `df_backend.py` `stage_context` | Target wheels must match `SOURCE_WHEEL_SHA256` in `df_adapter_profiles.py`, which holds x86-64 hashes. Keep ARM hashes in a new file outside the hashed list, after checking that each ARM wheel's Python API matches the profile. |
| `df_backend.py` `check_readiness` | Requires 16 GiB available, which a 16 GB Mac cannot give. Set the cohort's threshold in its own config before timing. The largest memory peak in the desktop's 1M monthly run was 0.49 GiB. |
| `serialization_backend.py`, `serialization_campaign.py`, `scripts/run-*.sh` | Paths, context names and approved hashes name the desktop's files. |

`base-image.json` records the multi-platform index `sha256:a36c24f9cbdf4fd0f52d67f0823eeac19c2028c637cecc392d97f980d4fec56b`.
Take the `linux/arm64` image from that same index and pin its own digest.

The readiness check sees only the VM. Add a check on the macOS side for mains
power, Low Power Mode, other CPU use, swap and thermal pressure before a run, and
record thermal pressure during it.

### 3. Prove the results are correct, untimed

1. Generate the fixtures in the VM and compare them with
   `config/benchmarks/desktop-fixture-digests.json`. The data files and reference
   results must match. Dataframe manifests also record the Python build, so their
   own hashes may differ. If a data file differs, copy the desktop's fixture
   rather than accept a different input.
2. Get wheels from PyPI and check their hashes. Build offline, as on the desktop.
3. Run every correctness check on the tiny and full-size fixtures. Keep failures.
4. Add tests for the platform handling, and run the existing benchmark tests to
   show the x86-64 selections and hashes have not changed.

### 4. Stop and report before timing

The owner's request covers building and untimed checks. **Every timed stage needs
their separate go-ahead.** Report coverage, failures, disk use, the VM settings
and the exact command for the first stage.

The first timed stage is also the test of the Mac itself. Report same-version
repeat ratios, spread within releases, drift from first block to last and thermal
events beside the desktop's figures. On the desktop, seven of nine repeat ratios
were within 5% of 1 and the median spread was 4.6%. The JSON probe has no
same-version repeats, so before timing propose a short, separate repeatability
check and agree with the owner what would make the Mac too noisy to continue.

While timing: plugged in, lid open, awake, Low Power Mode off, nothing else
running. Do not turn off security features or change system settings without asking.

## Working rules for this machine

- Work on the `macbook-benchmarks` branch and change benchmark files only. The
  census and its supplement are being worked on elsewhere.
- **No GitHub API calls** (`gh`, or anything using a token) while the supplement
  crawl runs on the desktop. Ordinary `git` pull and push are fine. PyPI and the
  public container registry need no credentials.
- The Mac needs no GitHub token, bucket keys or `config/local.yaml` secrets. Do not
  copy them there.
- Raw results, images, wheels and fixtures stay out of Git. Never overwrite or
  delete a failed or partial run. The owner copies finished run directories to the
  desktop under `data/benchmark-local/macbook-air-m4/` for the comparison.
- Commit when the owner asks, and do not push without being asked.
