# Release-level performance investigation — 2026-12-21

The goal is to explain specific changes, not infer AI authorship from a
release date, title or speedup. These are mechanism hypotheses supported by
release notes, measured paths and archive metadata, not isolated causal
effects of PRs. Source URLs below were inspected on 2026-12-21.

## Reproduce

```bash
POLARS_MAX_THREADS=2 .venv/bin/python scripts/analyze-dataframe-release-mechanisms.py
```

The script revalidates the full original campaign and reconstructs 315
adjacent selected-version case transitions from the raw observations, records the non-focal dependency changes from frozen
wheel pins, six-block diagnostics including native representation and
median core equivalents, and wall/CPU speedup. It crosswalks named PRs
from the pandas 3.1.0 documentation to the already archived ASV commit
metadata by exact PR number, and joins prior persistent performance
candidates by exact SHA. Outputs in
`data/derived/performance-release-mechanisms/`:
`transition_audit.parquet`, `pandas_31_pr_crosswalk.parquet`,
`pandas_31_asv_candidate_matches.parquet`. No benchmark or target import.

## 1. pandas: the strongest measured change

| Transition | Workload | Wall speedup | 95% paired interval | CPU speedup |
|---|---|---:|---|---:|
| 3.0.6 → 3.1.1 | CSV | 1.672 | 1.543–1.812 | 1.673 |
| 3.0.6 → 3.1.1 | Group | 0.745 | 0.600–0.926 | 0.750 |
| 3.0.6 → 3.1.1 | Report | 1.083 | see transition table | see transition table |
| 2.2.3 → 2.3.0 | CSV | 1.328 | 1.272–1.385 | 1.325 |
| 2.3.3 → 3.0.0 | Group | 1.225 | 1.023–1.468 | 1.235 |

Pandas' 2026 CSV endpoint speedup is 1.957×. It accounts for **61.9% of
the net equal-weight log-speed improvement** across its three cases that
year; the 3.0.6→3.1.1 CSV jump alone accounts for 47.4%. This is an exact
log-index decomposition, not a causal contribution estimate.

The [3.1.0 release notes](https://pandas.pydata.org/docs/whatsnew/v3.1.0.html)
document faster tokenization/conversion and a new parallel reading path,
with a new configurable thread cap. The adapter explicitly requests
the native C parser with fixed numeric types, `str` for text and
`keep_default_na=False`, from a local file. One logical CPU was pinned;
CSV median CPU core equivalents remain 0.996 on both releases. Dtypes
are unchanged between these versions (including native pandas str
columns), as are all non-focal dependency wheel pins. This supports a
serial CPU-work reduction consistent with the parser optimizations, not
a gain from using more cores. Arrow canonicalization remains in the
timed phase; exact native parse/conversion contributions are unmeasured.

The following are examples from the archived ASV commit crosswalk
(PR title descriptions, not inferred authorship):

| PR | Commit-date (UTC) | Mechanism |
|---|---|---|
| [65347](https://github.com/pandas-dev/pandas/pull/65347) | Jun 25 | Faster integer conversion |
| [65283](https://github.com/pandas-dev/pandas/pull/65283) | Jul 4 | Emit Arrow-backed strings directly in C parser |
| [64515](https://github.com/pandas-dev/pandas/pull/64515) | Jul 5 | SIMD tokenization |
| [64347](https://github.com/pandas-dev/pandas/pull/64347) | Jul 9 | Parallel input parsing |
| [66274](https://github.com/pandas-dev/pandas/pull/66274) | Jul 26 | SIMD tokenizer fast path |
| [68379](https://github.com/pandas-dev/pandas/pull/68379) | Sep 14 | Batch string conversion |
| [68380](https://github.com/pandas-dev/pandas/pull/68380) | Sep 15 | Batch numeric conversion |

Of 37 specified documentation PRs (25 CSV and 12 other group/join-related
references), 32 match archived commit metadata. The prior verified ASV
candidate windows match seven benchmark names at the exact SHA for PR
65283. Their pre/post changes range 1.51×–2.91×; examples are comment
parsing, unsigned integer reads, categorical reads, and mixed/parallel
CSV benchmarks. This is convergent evidence of a localized parser change.
It is **not** seven independent effects, nor proof that PR 65283 caused
all of them; each comparison spans 5+5+5 observations in one stratum,
not a single parent edge, and it is a selected candidate sample.
There are no PR body/diff records in the ASV metadata. Subsequently,
public PR detail JSON for seven pandas and four Polars candidates was
archived locally (see [input inventory](performance_expansion_inputs.md)).
PR comments, commit lists and diffs have not been acquired; AI attribution
and implementation verification have not yet been performed.

Other results:

- The new parser does not explain a regression in our in-memory group
  workload, which reads prepared Parquet data then filters and
  aggregates unsorted high-cardinality integer keys. Several 3.1
  group-by note items concern already sorted inputs or sort=True and
  do not match our sort=False route. Same dependencies and dtypes,
  CPU regression corroborates the wall change. Isolate filter,
  gross-column creation, aggregate and Arrow conversion separately,
  alongside whole task, at 3.0.6, 3.1.0, 3.1.1, 3.1.2 before attributing.
- The [3.0.0 release notes](https://pandas.pydata.org/docs/whatsnew/v3.0.0.html)
  describe default dedicated strings and copy-on-write. Indeed the
  measured native columns change from object to str, but NumPy also
  changes from 1.26.4 to 2.2.6. The group and report speedups cannot
  be assigned to pandas source alone. Planned bridge: a 2.3.3
  environment with the NumPy 2.2.6 lock, and controlled object vs
  dedicated string/Copy-on-Write sensitivity subject to API support.
- The [2.3.0 notes](https://pandas.pydata.org/docs/whatsnew/v2.3.0.html)
  discuss opt-in future behavior; it is not enabled in our adapter,
  native string columns remain object, and pins did not change.
  A strong 1.328× improvement remains unexplained. Do not attribute
  it to new string representation. Explore intervening parser and
  conversion commits and wheel build changes; inspect pinned source
  against actual calls. The 2025 jump is evidence against presenting
  every large improvement as uniquely a 2026 phenomenon.

## 2. DuckDB: independent historical parser improvements

[0.10.0 announcement](https://duckdb.org/2024/02/13/announcing-duckdb-0100):
CSV state-machine rework. Our 0.9.2→0.10.0 CSV factor is 1.431 (CI
1.384–1.480) and CPU factor 1.422, with dependency pins held fixed.
This is an important earlier counterexample.

[1.2.0 announcement](https://duckdb.org/2025/02/05/announcing-duckdb-120):
parallel newline detection and changed CSV defaults. Our 1.1.3→1.2.0
CSV factor is 1.119 (CI 1.110–1.128), CPU factor 1.122. The announced
newline optimization specifically targets parallel execution, so we
cannot assign our one-core effect to it. CSV semantics and defaults changed;
our explicit schema and canonical output check guard fixture equivalence,
not malformed-input behavior. Candidate tests: one-core parsing, fixed
schema, result conversion, strict-mode semantics on qualified versions.

## 3. Polars: distinguish engine changes and noisy spikes

[Python Polars 2.2.0 release](https://github.com/pola-rs/polars/releases/tag/py-2.2.0)
includes CSV field-index/mask, field splitting, and scanning improvements
(PRs 30639, 30626, 30597, 30414). The observed 2.1.0→2.2.0 CSV speedup
is 1.188 (CI 1.165–1.210), CPU 1.166, with unchanged NumPy, Arrow
and logical dtypes. The matching polars-runtime-32 change is part of
the delivered native engine, not an unrelated dependency. Strong
mechanism candidate, but individual PR effects remain unmeasured.

The 1.40.1→1.41.2 high-cardinality group drop (0.717× wall, 1.001× CPU)
and 1.41.2→1.42.1 rebound (1.477× wall, 1.045× CPU) both have wide
intervals including 1. No substantive software-performance jump claim
from those wall ratios. This is precisely why runtime conditioning,
repetition and IO diagnostics are necessary.

## 4. Next verification stages (not run)

1. Freeze original candidate selection (including negative and old-period
   changes) and get actual upstream commit/PR bodies, diffs, ancestry and
   CI benchmark checks in one authorized research acquisition; use
   existing repository snapshot workflow and respect one GitHub stream.
   Record positive explicit AI attribution, ambiguous marker and not
   observed (not equivalent to human-only). No guess from author name
   or writing style. Scope to candidate PR plus matched noncandidate
   changes in same code paths and era.
2. Add explicit native parser-only and Arrow conversion-only diagnostics
   to a separate protocol. Preserve user-facing end-to-end result
   materialization as primary. Qualify integer-only, string-heavy,
   mixed, and small/large CSV files; cross one and fixed multicore
   affinity; force mode.max_threads=1 on supported pandas versions.
3. For individual-PR causal mechanism tests, build same-toolchain
   parent/child or controlled revert pairs after ancestry and dependency
   closure checks, report source-build arm separately from wheel panel.
   Avoid expanding this into full source-build history before probe.
4. Use release notes to explain measured results, not to define the
   benchmark basket after seeing them. Explicitly retain unexplained
   changes and regressions in the study.

No timed run, data upload or census GitHub crawl was launched. The targeted public PR detail acquisition above is separate from the census crawl.
