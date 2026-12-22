# Scientific computing pilot proposal

Status: design only; no new package environments or timed runs.
The local dataframe qualification remains the immediate priority.
The pinned scikit-learn ASV acquisition covers 764 file records and ends
in February 2024, so it cannot answer the main 2025–26 question.
See [public benchmark snapshot](performance_public_snapshot_2026-12-21.md)
for source and caveats, including the May 2023 BLAS transition.

## Initial scope

Use Python scikit-learn, NumPy and SciPy packages, not standalone native
kernels. These are complements in many workflows; compare each against
its own earlier versions. For convergence, only compare equivalent
tasks with the same input/output contract. Treat direct linear algebra
and complete model fitting as separate levels.

| Workload | Main API | Primary output checks |
|---|---|---|
| Dense least squares | LinearRegression.fit | residual norm, predictions/rank |
| Ridge | Ridge.fit, explicit solver | objective, predictions |
| Lasso | Lasso.fit, fixed tolerance | objective, predictions, convergence |
| Binary logistic regression | LogisticRegression.fit, explicit solver | objective, predictions, convergence |
| KNN classification/regression | KNeighborsClassifier/Regressor.fit and predict separately | neighbors/predictions; avoid ties or define tolerance |
| Tree and random forest fit/predict | DecisionTreeClassifier / RandomForestClassifier | held-out metric, model settings, seeds |
| PCA / truncated SVD | PCA / TruncatedSVD | explained variance, reconstruction error |
| Preprocessing pipeline | StandardScaler + estimator / Pipeline | identical transform semantics and held-out predictions |
| Dense numeric kernels | numpy matrix multiply, sum/mean, masked reduction | numerical error by dtype |
| System solve/decomposition | scipy.linalg.solve, QR; scipy.sparse operations | residual norms, shape and sparse format |

Start with OLS, logistic regression, dense matrix multiplication and a
standardize + fit + predict pipeline as four sentinel workloads. Then
expand to the remaining cases. The Python estimator interface, not a
particular underlying kernel, is the primary contract.

## Fixtures and semantic constraints

- Freeze a public real-world regression and classification dataset (with
  license/provenance) and deterministic synthetic matrices with explicit
  dense/sparse dimensionality, conditioning and feature distributions.
  Generate fixtures once; store hashes and stable split indices; no
  network download, feature engineering or RNG inside the timed region
  unless that is explicitly the tested workload.
- Proposed synthetic dimensions for qualification: dense 10k×32 and
  100k×128; separate sparse 100k×1024 at 1% density. Adjust after memory
  and feasibility checks; do not silently pool variable scales. Linear
  algebra uses fixed dtype, layout, shape and conditioning.
- Fix train/test split, dtype, solver, tolerance, stopping rules, number
  of trees, n_jobs and random_state where applicable. Explicitly pin
  algorithm-specific defaults that changed version. Separate a secondary
  user-default arm if default changes themselves are of interest.
- Record objective or prediction quality, iteration count, convergence
  warnings and failure state. A quicker unconverged fit is not a speedup
  at equal work. Predeclare absolute/relative tolerances by workload;
  factor sign, equivalent rotations and unstable near-ties can make
  component-by-component equality invalid. Do not measure a feature
  prior to its supported API and equivalent semantics.
- For prediction, prebuild the estimator outside the timed phase from
  the same frozen training data in each environment. Do not reuse
  pickles across historical versions. Record model size/structure; if
  prediction is faster because learned model complexity changed, disclose
  it. Full pipeline measures fit plus materialized predictions.

## Version and dependency design

Select last eligible stable PyPI release available by each monthly
midpoint, November 2022–December 2026, using the dataframe release
acquisition conventions; deduplicate builds. First qualify 2022, 2024,
2025, 2026 anchor environments, then expand. No claim that every
historical dependency can coexist with current Python. Lock exact
wheel hashes and dependency closure, including BLAS/OpenMP libraries,
platform, interpreter and libc. Record search failures and missing months
without making them zeros or substituting unsupported releases.

Two complementary arms:

1. A contemporary compatible dependency lock and pinned interpreter
   whenever possible (end-user stack progress, not library-only effects).
2. A constant dependency lock for contiguous compatible version spans
   (better isolation of focal library changes). Separate explicitly
   labeled bridge runs whenever ABI or interpreter compatibility forces
   a new lock, do not concatenate incompatible spans as a primary index.
   For NumPy/SciPy focal changes, control the other package and linked
   BLAS where realistically possible. Wheel-bundled BLAS changes are
   genuine delivered-package changes but not necessarily target source
   changes.

Use threadpoolctl diagnostics in each environment and set BLAS, OpenMP,
and library thread counts/affinity. A secondary fixed multicore
configuration measures parallel scaling. Record linked BLAS identity,
SIMD dispatch and compiler/wheel tags where available. Source-build
experiments are a distinct hardware/toolchain arm, not part of the
primary wheel panel.

## Timing and replication

Reuse current container/hardware/readiness/blocked-randomization framework,
but implement an independent scientific-computing worker contract.
Run tiny correctness checks first, then untimed full-scale checks. Begin
with six randomized blocks, newest A/A anchors, CPU and wall elapsed
time, phase and lifetime RSS, allocated output size, page faults, I/O,
and runtime/thermal/resource diagnostics. Separate first-use from warmed
runtime, fit from predict and preloaded from disk end-to-end. Select
conditioning after the dataframe probe. Estimate worker duration and
memory per qualified scale; increase blocks if observed noise requires
it, before collecting the full monthly panel.

No new version-specific wheel acquisition or tests are implied by this
design; a separate frozen manifest, offline build, API compatibility and
metric qualification are needed before timing.

## Draft implementation (2026-12-21)

A draft machine-readable protocol is in
`config/benchmarks/scientific-pilot/protocol-draft.json`.
It includes explicit cases, scales and candidate interpreter matrices.
Five sentinel tasks now include SciPy solve as well as NumPy GEMM,
OLS, logistic fit and logistic preprocessing pipeline; ridge, lasso and
KNN prediction are secondary cases. Nothing is authorized for timing.

Manually checked stable release history anchors (not verified wheel
availability, dependency lock, or exact upload timestamps):

| Midpoint | NumPy | SciPy | scikit-learn |
|---|---|---|---|
| Nov 2022 | 1.23.4 | 1.9.3 | 1.1.3 |
| Dec 2024 | 2.2.0 | 1.14.1 | 1.6.0 |
| Dec 2025 | 2.3.5 | 1.16.3 | 1.8.0 |
| Dec 2026 | 2.5.5 | 1.18.1 | 1.10.0 |

Sources: [NumPy](https://pypi.org/project/numpy/#history),
[SciPy](https://pypi.org/project/scipy/#history), and
[scikit-learn](https://pypi.org/project/scikit-learn/#history)
release histories inspected December 21. Full project metadata snapshots
and wheel pins still required. In particular later releases may exclude
Python 3.11; do not pick an earlier compatible version and label it
as the selected latest release. Keep separate interpreter cohorts
(and bridge compatible versions). Metadata glibc platform matching uses
a provisional maximum 2.36; change after choosing an actual image,
not from observed performance. Current yanking flags are not historical
yank times.

Offline candidate generator (after archiving the three full PyPI JSON
project histories into this directory, via PyPI's JSON API; no wheel
downloads necessary):

```bash
.venv/bin/python -m little_helper.performance.scientific_plan \
  data/benchmark-local/scientific-metadata \
  data/benchmark-local/scientific-v1/release-candidates.json
```

Two candidate interpreter versions, 50 cutoffs and 3 packages = 300
calendar/interpreter cells. Highest stable version chosen independently
of interpreter availability; incompatible/missing wheels retained as
missing. The generator records metadata hashes, selected versions and
candidate artifacts, not verified locks. No acquisition performed here:
the prior dataframe metadata archive has only selected NumPy release
records, no full scientific project histories.

`scientific_cases.py` contains a pure Python fixture generator and
native materializing closures with separate untimed validation:
float64 little-endian arrays with SHA-256 (independent of NumPy RNG),
heterogeneous feature scales and noisy labels, train/test partitions.
GEMM exact binary-rational spot products and all row checksums;
diagonally dominant solve with known solution; independent stationarity
/ objective checks for OLS, ridge, lasso and logistic regression;
pipeline prediction check; KNN sampled independent neighbor calculation
with boundary-tie rejection. Stationarity tolerance of 1e-4 is provisional
and must be qualified against independently high-accuracy references,
held-out quality bounds and convergence warning capture. Sampled
checks do not prove all output entries are correct. Fixture writer streams rows into eight files with incremental SHA-256,
so no complete Python matrix is held during generation. Large-scale
qualification remains deferred. No target dependencies
installed and native calls not executed. Three lightweight tests verify
metadata selection, full calendar and tiny fixture reproducibility.
Extension: fixed public real datasets (candidates: sklearn's
[diabetes](https://scikit-learn.org/stable/modules/generated/sklearn.datasets.load_diabetes.html)
and [breast cancer](https://scikit-learn.org/stable/modules/generated/sklearn.datasets.load_breast_cancer.html)
datasets as tiny sanity fixtures, plus larger appropriately licensed
datasets for realistic timed work). Freeze one extracted dataset copy
instead of calling version-specific loaders. Never pool small and
large fixture estimates.

Remaining before any timing: explicit dependency resolution/lock
cohort and wheel METADATA verification, fixed real-world fixture
acquisition and correct numerical tolerances, standalone scientific
worker integration for resource limits and warmup, two untimed
qualification stages, frozen schedule and readiness. No timed launcher
exists yet; the dataframe timing protocol remains unchanged.
