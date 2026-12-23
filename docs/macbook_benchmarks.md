# MacBook Air M4 benchmark cohort

2026-12-23. Plan and brief for running the Phase 2 benchmarks natively on the
owner's MacBook Air M4, as a second and separate machine. **Nothing is built or
timed on it yet.** Read the [performance handoff](performance_handoff.md) first;
its rules apply here too.

## Goal: the same tests, not the same device

Both machines run the same releases, tasks, inputs and correctness checks. Each
gives its own answer to "how did speed change across releases?", and we compare
those answers: direction, size and timing of the changes.

- **Never pool or splice timings across machines**, and do not report Mac-versus-Ryzen
  speed. Every comparison starts from change within one machine.
- A trend on both machines is stronger evidence that the software itself changed.
  A trend on only one is still a finding, but the chip, operating system and
  compiled build all differ, so this design cannot say which one caused it.
- The Mac is current consumer hardware that many developers use. It is one fanless
  laptop, so it does not stand for consumer hardware in general or for servers. The
  Ryzen 7 7700X is a consumer chip too.

## Decision: a native macOS harness

Decided by the owner on 2026-12-23, replacing an earlier plan to use a Linux
virtual machine. Matching the desktop's operating system is not needed to compare
trends, and native is what a Mac user actually runs. No virtual machine,
container or Rosetta for anything measured.

### Apple silicon wheels for the releases already selected

Checked offline on 2026-12-23 against the PyPI metadata saved on 2026-12-20/21,
for CPython 3.11. File names and tags only; nothing was downloaded or installed.

| Suite | Library | Releases | Native macOS |
|---|---|---:|---:|
| JSON | orjson | 36 | 36 |
| JSON | ujson | 12 | 12 |
| JSON | python-rapidjson | 15 | 10 |
| JSON | msgspec | 18 | 18 |
| Dataframe | pandas | 27 | 27 |
| Dataframe | Polars | 50 | 50 |
| Dataframe | DuckDB | 31 | 31 |

- python-rapidjson 1.9 to 1.13 have no Apple silicon wheel, so its series starts in
  December 2023, not November 2022. Record the five as `environment_unavailable`;
  do not substitute releases or build from source. Compare it, and any pooled JSON
  figure that includes it, only over months both machines have, and recompute the
  desktop figure for those months.
- PyArrow 18.1.0, which every dataframe environment uses, was not in the saved
  metadata. Check it first.

## What stays the same and what changes

| Same as the desktop | Different on the Mac |
|---|---|
| Selected releases and their months | Apple silicon wheels, with their own lock and hashes |
| Workloads, and what each timing includes | A macOS runner and measurement code |
| Fixture data and reference results | One virtual environment per release, not a container |
| CPython 3.11.16 | A native arm64 build of it; record its source and compiler |
| One thread, a fresh process per observation | No CPU pinning: macOS chooses the core |
| Block counts, randomized order, same-version repeats | No hard memory limit; record peak memory instead |
| Correctness checks before and after timing | Mac-specific readiness checks |

## What to run

| Order | Stage | Observations | Desktop status |
|---:|---|---:|---|
| 1 | Dataframe monthly sentinels | 1,998 | **Complete**, so this gives the first two-machine comparison |
| 2 | JSON `runtime-probe` | 960 of 1,020 | Ready, not timed |
| 3 | Dataframe `runtime-probe` | 432 | Ready, not timed |
| 4 | JSON monthly, one arm | 2,460 of 2,610 | Ready, not timed |
| 5 | Dataframe expanded 1M, one arm | 918 less any cold-file cases | Needs validation |

Lower JSON counts exclude the five python-rapidjson releases. Use the same arm
(first use or hot runtime) on both machines, chosen after the probes and not by
which shows more improvement. The desktop's 76 minutes for stage 1 says nothing
reliable about the Mac.

Not now: 5M rows, four cores (the M4 mixes fast and slow cores) and scientific
computing (not ready on any machine). Leave out the three cold-file cases unless
the harness can prove the file was not cached; the desktop's method is Linux-only.

## Work for the Mac agent

### 1. Look before building

Record the Mac model, core counts, memory, free disk, macOS version and power mode.
Estimate the disk needed for about 185 virtual environments and tell the owner if
space is short. The desktop's x86-64 wheels for the 108 dataframe releases are
about 2.2 GB compressed; installed copies are larger.

### 2. Build the Mac harness beside the existing one

Put the code in its own modules, for example `src/little_helper/performance/mac_*.py`,
and its records in `config/benchmarks/macbook-air-m4/`: wheel locks, a protocol
naming the desktop protocol it follows, and any exclusions.

**Import these without editing them.** They define the tests, and the desktop's
images and validation reports are tied to their hashes:

- `df_contract.py`, `df_adapters.py`, `df_adapter_profiles.py`, `df_dataset.py`
- `serialization_cases.py`, `serialization_validate.py`

Also leave alone `df_worker.py`, `df_cache.py`, `df_metrics.py`,
`serialization_worker.py`, and the existing protocols, release grids and wheel
locks. The first three and the JSON worker rely on Linux features, so write Mac
equivalents. If a shared file cannot work on macOS as it stands, stop and explain
why; do not fork the test definition.

Details that are easy to get wrong:

- **Timing boundary:** match `measure` in `df_metrics.py` and `timed_case` in
  `serialization_worker.py`: what is prepared before the timer, garbage collection,
  warmups, repeat counts and what the timer covers.
- **Peak memory:** `ru_maxrss` is in bytes on macOS and kilobytes on Linux. macOS
  has no equivalent of the Linux per-phase reset, so label it a whole-process peak.
- **Wheel choice:** `releases.py` and `package_panel.py` accept x86-64 Linux only,
  and `lock_candidates.py` and `df_artifacts.py` assume it for dependency markers.
  Keep the selected versions and choose only the matching Mac file. If you extend
  these files, x86-64 Linux stays the default with unchanged output.
- **Adapter profiles:** they were derived from x86-64 wheels and hold those hashes.
  Check that each Mac wheel's Python API matches its profile, and keep the Mac
  hashes in a new file.
- **Core choice:** run workers at a high-priority quality of service so macOS favors
  fast cores. This is a preference, not a guarantee; record what can be observed.
- **Old packages run without a container here.** Install only hash-checked wheels,
  offline, one environment per release. Run workers with a minimal environment
  holding no credentials, and block their network access if it can be done without
  changing system settings.

Before each run, check: mains power, Low Power Mode off, little other CPU use, no
swapping and no thermal pressure. Record thermal pressure during the run. Choose
the thresholds before timing. The desktop's rule of 16 GiB available memory need
not apply: the largest peak in its 1M monthly run was 0.49 GiB.

### 3. Prove the results are correct, untimed

1. Generate the fixtures and compare them with
   `config/benchmarks/desktop-fixture-digests.json`. The data files and reference
   results must match. Dataframe manifests also record the Python build, so their
   own hashes may differ. If a data file differs, copy the desktop's fixture rather
   than accept a different input.
2. Get wheels from PyPI, check their hashes and install them offline.
3. Run every planned correctness check on the tiny and full-size fixtures. Keep
   failures.
4. Test the new code, and run the existing benchmark tests to show the x86-64
   selections and hashes have not changed. Tests that need Linux may be skipped on
   macOS with a stated reason, not deleted.

### 4. Stop and report before timing

The owner's request covers building and untimed checks. **Every timed stage needs
their separate go-ahead.** Report coverage, failures, disk use, anything that
differs from the desktop's tests, and the exact command for stage 1.

Stage 1 is also the test of the Mac itself: it includes 54 same-version repeats.
Report their ratios, the spread within releases, drift from first block to last and
thermal events beside the desktop's figures. There, seven of nine repeat ratios
were within 5% of 1 and the median spread was 4.6%. Before timing, agree with the
owner what would make the Mac too noisy to continue.

While timing: plugged in, lid open, awake, nothing else running. Do not turn off
security features or change system settings without asking.

## Working rules for this machine

- Work on the `macbook-benchmarks` branch and change benchmark files only. The
  census and its supplement are being worked on elsewhere.
- **No GitHub API calls** (`gh`, or anything using a token) while the supplement
  crawl runs on the desktop. Ordinary `git` pull and push are fine. PyPI needs no
  credentials.
- The Mac needs no GitHub token, bucket keys or `config/local.yaml` secrets. Do not
  copy them there.
- Raw results, environments, wheels and fixtures stay out of Git. Never overwrite or
  delete a failed or partial run. The owner copies finished run directories to the
  desktop under `data/benchmark-local/macbook-air-m4/` for the comparison.
- Commit when the owner asks, and do not push without being asked.
