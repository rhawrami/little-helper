# Longitudinal serialization pilot

2026-12-21. All 81 selected CPython 3.11 releases are locked, built and
correctness-checked ([status](#environment-qualification)), and the
[timing runner](#timing-runner) is ready. Nothing has been timed. Complements the dataframe and scientific computing
families. Scope is JSON first; MessagePack, Protocol Buffers and other wire
formats are separate future comparisons, not commensurate JSON workloads.

## Project sample

Four native Python packages with stable public JSON APIs and historical
release records. Start with untyped Python dict/list/scalar↔UTF-8 JSON so
projects perform equivalent logical tasks. Use Python stdlib json as a
same-interpreter control, not a fifth independently versioned project.

| Package | Binding/route | Why |
|---|---|---|
| orjson | Rust-backed, native bytes output | Important optimized serializer |
| ujson | C-backed, native str output | Long-lived popular API; documented maintenance-only policy provides an interesting contrasting release history |
| python-rapidjson | RapidJSON C++ binding, native str output | Different native engine and packaging history |
| msgspec | Native JSON encode/decode, bytes output | Other untyped JSON implementation; typed validation and MessagePack available for later separate panels |

Sources inspected 2026-12-21: [orjson](https://github.com/ijl/orjson),
[ujson](https://github.com/ultrajson/ultrajson),
[python-rapidjson dumps](https://python-rapidjson.readthedocs.io/en/latest/dumps.html)
and [loads](https://python-rapidjson.readthedocs.io/en/latest/loads.html),
[msgspec usage](https://msgspec.dev/usage).
PyPI release histories: [orjson](https://pypi.org/project/orjson/#history),
[ujson](https://pypi.org/project/ujson/#history),
[python-rapidjson](https://pypi.org/project/python-rapidjson/#history),
[msgspec](https://pypi.org/project/msgspec/#history).
These pages establish the APIs and the release history exists; historical
wheel-level availability and historical option compatibility are not
verified. In particular do not treat ujson's slower release cadence or
maintenance policy as proof of absent AI-assisted work.

## Calendar and environments

Reuse exact UTC monthly midpoint selection, Nov 2022–Dec 2026. Select
highest stable non-yanked version published before the cutoff, then
evaluate compatibility (not the inverse). Snapshot yanking status is
not historical yanking time. Two candidate interpreter arms, CPython
3.11.16 and 3.13.0, provisional manylinux/glibc <=2.36 x86-64 wheel tags.
Prefer common interpreter throughout; use newer-interpreter bridge only
when separately needed and qualified, never substitute a different
release or silently chain incompatible cohorts. Actual container base,
libc and wheel tags must be verified. Different bundled native libraries,
compilers and build options are delivered-package progress, not a
focal-source-only result. Record source tag, wheel hash, linked components
where feasible, ABI, actual runtime version and exact platform.

The metadata-only generator creates 4 x 50 x 2 = 400 candidate rows.
Deduplicates preferred wheel candidates by release, interpreter and
artifact digest (a later publication of a different wheel gets its own
candidate identity). Do not rerun carry-forward calendar cells. Stdlib
control measured independently per interpreter/cohort. Missing cells
remain missing, not zero/change-free observations.

Full PyPI project JSON responses not yet saved, no actual candidate
calendar generated. When authorized, acquire metadata only:

```bash
dir=data/benchmark-local/serialization-metadata/2026-12-21
# Use actual acquisition date instead if run later; do not overwrite snapshots.
mkdir -p "$dir"
for name in orjson ujson python-rapidjson msgspec; do
  test ! -e "$dir/$name.json" || exit 1
  curl --fail --silent --show-error --location \
    "https://pypi.org/pypi/$name/json" -o "$dir/$name.json.tmp" || exit 1
  mv "$dir/$name.json.tmp" "$dir/$name.json"
done
.venv/bin/python -m little_helper.performance.serialization_plan "$dir" \
  data/benchmark-local/serialization-v1/release-candidates.json
```

This records metadata hashes, available candidate artifact URLs and
hashes; it is not wheel download, dependency resolution, installed
metadata/RECORD verification, immutable image context or a lock.
Do not run archived code until dependency verification and container
isolation are in place. The exact same native task API must be checked
historically; unavailable options or features recorded rather than
emulated. Dataframe probe has priority on desktop.

## Task basket

Semantics: output fully materialized compact UTF-8 JSON bytes and
untyped decoded values, same input bytes/objects for every target.
Default stable ordering of input dictionaries; comparison ignores order
of object keys (array and NDJSON order must match). Escape forward
slashes/HTML only when required, no pretty printing, allow alternate
valid spellings for numbers and escaped strings, record output bytes
as separate metric. For APIs returning str, include UTF-8 encoding
in the encode phase. No string decoding outside the timed decode
phase for libraries accepting bytes. A separate native-return
microbenchmark could help isolate conversion but must not be ranked
against the primary wire-ready output.

| Case | Real workload profile | Timed phase |
|---|---|---|
| request-encode | Heterogeneous small HTTP requests | dict→UTF-8 bytes per document |
| request-decode | Same small requests | bytes→dict per document |
| catalog-encode | Nested inventory/API response | object→single JSON payload |
| catalog-decode | Large inventory response | payload→materialized object |
| telemetry-encode | Numeric, boolean/null array-of-arrays | object→single JSON payload |
| telemetry-decode | Telemetry sample batch | payload→materialized object |
| events-encode-ndjson | Logging/event batch | encode and LF-join |
| events-decode-ndjson | Event ingest | split input and materialize records |
| events-filter-ndjson | Filter and project purchase records | split, decode, filter, project, encode, join |

The five sentinels are request encode/decode, catalog encode/decode and
NDJSON pipeline; full expansion adds telemetry and standalone NDJSON.
For batch request cases split fixture into individual messages outside
the phase; for NDJSON the split/join cost is integral to workload. The
Python loop/shared pipeline can dominate tiny inputs; report complete
user-level throughput and consider separate native call diagnostics,
never subtract an estimated loop cost from primary measurements.
msgspec uses the top-level untyped encode/decode, not reusable
Encoder/Decoder objects or typed Structs. A separate reusable codec arm
is interesting but should be applied only to supported equivalent APIs
and compared within that arm.

Current fixtures are deterministic synthetic realistic profiles, *not*
actual production traffic. Strings include mixed ASCII/Unicode, URLs,
control escapes, varied keys and nested structures. Numbers are finite
small integers within interoperable range and exactly representable
binary fractions (no negative zero). This avoids representational
rounding differences while testing mixed numerical workloads. Add a
separately qualified decimal precision and uncommon-number stress
basket, not conflated with performance on common exact fixtures.

| Scale | Requests | Catalog rows | Telemetry rows | NDJSON events |
|---|---:|---:|---:|---:|
| Tiny | 12 | 32 | 64 | 24 |
| Standard | 256 | 4,096 | 16,384 | 4,096 |
| Large | 1,024 | 32,768 | 131,072 | 32,768 |

Record exact bytes read/written, not assumed sizes. Include real public
fixtures before full campaign (e.g. GitHub response, event records,
geographic coordinate data and inventory catalog like examples in
[orjson benchmark documentation](https://pypi.org/project/orjson/3.10.3/)
and [json_benchmark](https://github.com/TkTech/json_benchmark)).
Verify redistribution license and provenance, avoid exposing personal
records, freeze exact artifact hashes, schema and input form. Do not
pool synthetic and real workload classes without explicit weighting.

## Correctness and runtime conditioning

Fixture generation streams UTF-8 bytes and incremental SHA-256, with
document and row counts, no dependency on a target library. Load checks
fixture hash, file size, schema and record count. For encode output use
independent stdlib UTF-8 parse, reject duplicate keys and nonfinite
numbers, validate full recursive type and value equality (bool/int/float
not interchangeable), compact byte output, and exact NDJSON document
count and LF termination. Verify input objects haven't been mutated;
independent reference objects are held outside the timed operation.
For decode the same parser serves as reference, checking all fields.
For pipeline the expected projected list is computed separately,
outside phase. Output materialization stays inside the phase; validation
outside. Float fixture comparison is exact; future floating workloads
need explicitly established tolerances/round-trip guarantees.

These checks do not assert universal RFC compatibility: malformed
UTF-8/JSON, duplicate keys, nonfinite/overflowing values, huge integers,
non-string keys, typed/native objects, and very deep nesting have
different APIs and safety semantics. Separate these into untimed
compatibility matrix; do not include unsupported features in the
common basket. The performance cohort uses valid data only.

Keep bytes/objects resident and fixed across environments, read no
datasets/network inside primary region. GC policy and first-use vs
warmed repeated-object conditioning must be qualified. Repeated
key strings or input objects can benefit caches or allocator reuse;
counterbalance first-use and warmed arms with new objects outside
phase and identical value distributions. Record current CPU/RSS,
page faults, phase peak and input/output size as existing dataframe
harness allows. Separate fixed-CPU/thread, GC/runtime, and actual
file/network workflows. For small cases batch fixed heterogeneous
documents per timed call, record per-document latency/throughput,
not each document as independent replication. Track records/s and
MiB/s (decode bytes exact; encode input reference wire bytes and
actual output bytes reported separately). For pipeline record input
and output document counts. Report block-level paired latency/CPU
speedups; memory/bytes and correctness are separate outcomes.

Six complete randomized blocks with newest A/A anchors are provisional;
runtime probe estimates repetition, run order and setup costs prior to
full collection. See [Timing runner](#timing-runner) for the frozen stages.

## Implemented preparation

- `config/benchmarks/serialization-pilot/protocol.json`
- `src/little_helper/performance/serialization_plan.py`
- `src/little_helper/performance/serialization_cases.py`
- `src/little_helper/performance/serialization_validate.py`
- `tests/test_serialization_preparation.py`

Fixture-only command, separate from release selection/timing:

```bash
.venv/bin/python -m little_helper.performance.serialization_cases \
  --protocol config/benchmarks/serialization-pilot/protocol.json \
  --scale tiny --output data/benchmark-local/serialization-v1/fixture-tiny --generate
```

An isolated target environment with an independently verified wheel
and access to the module and fixture can run
`python -m little_helper.performance.serialization_validate --protocol PATH --fixture PATH --project PACKAGE --expected-version VERSION --output PATH`.
The report records protocol/fixture hashes, Python and installed
distribution version plus exact per-case checks. It is deliberately
not a timing authorization or full resource/isolation validation.

Twenty-one lightweight tests passed: synthetic dates and cutoff/wheel
missingness, deduplication, manifest reproducibility, nine all-tiny
stdlib task checks, strict reference/NDJSON and mutation-sensitive
semantics, fake adapter byte normalization and untimed report/version
mismatch. Target packages are never installed in the orchestrator.

## Environment qualification

Completed 2026-12-21 for CPython 3.11.16, the one interpreter with wheels
for all four libraries in all 50 months. The 3.13 arm is not built.

- `config/benchmarks/serialization-pilot/wheel-lock.json`: 81 releases
  (36 orjson, 12 ujson, 15 python-rapidjson, 18 msgspec) and a stdlib
  `json` control. Every wheel matched its PyPI digest, RECORD and METADATA;
  none needs another package at runtime.
- 82 images built offline on the dataframe campaign's pinned Bookworm base,
  in its dedicated rootless Podman store.
- Nine cases on the tiny and standard fixtures: 738/738 checks valid at each
  scale. No release needed a version-specific adapter. Encoded sizes are
  identical across all 82 environments for every encode case, so output size
  does not distinguish the libraries on these fixtures.

This shows equal results on these valid synthetic inputs only. It does not
cover the large fixture, malformed input or real documents, and it says
nothing about speed. Images embed the worker code and protocol, so changing
either means staging a new context, rebuilding and rechecking; the runner
refuses images that do not match the checkout.

Reproduce (new context, image and output names each time; nothing is overwritten):

```bash
CMD="uv run python -m little_helper.performance.serialization_backend"
$CMD acquire
$CMD stage context-04
$CMD build context-04 images-04.json
$CMD check context-04 images-04.json tiny check-04-tiny
$CMD check context-04 images-04.json standard check-04-standard
```

`fixture tiny` and `fixture standard` generate the inputs if they are absent;
`build --endpoints` builds only the oldest and newest release of each library.
Reports are under `data/benchmark-local/serialization-v1/` (ignored by Git):

| File | SHA-256 |
|---|---|
| `context-03/context.json` | `7fa39d1431cbae0e91730c4b47325b4127f4446a856bd5465d45b50f2696d414` |
| `images-03.json` | `f5c4ff06b99103e07d07035582a43d141ad9731e48cbdb413ecb37dbc378731e` |
| `check-03-tiny/validation.json` | `7a79d894e48a22338f7cf41eeae62bda7bc0ce6ddd92b4f189ae747b4a2ae400` |
| `check-03-standard/validation.json` | `397f79efa48a60aa1676f2e31151b832d2cb25aa560dbbd38f8e3028d5a561e9` |

`CONTEXT` and `IMAGES` in `serialization_campaign.py`, and the report names in
`run`, name the set above; update them when switching to a new one.

`check-03-tiny-interrupted` is a partial report: Podman took over 30 seconds to
remove a container while 82 new images were still being written to disk. No
check failed. The build now flushes to disk before returning.

This lock and these images are x86-64 only. The native macOS version for the MacBook Air is
planned [separately](macbook_benchmarks.md).

## Timing runner

`serialization_campaign.py` runs one fresh container per observation, pinned
to CPU 0, in randomized complete blocks. It reuses the dataframe campaign's
isolation, phase metrics and idle-host gate. Protocol SHA-256:
`3aaa70830e80acd471a03eda63c668b243921d0579bf5845e247422219740307`.

| Stage | Releases | Arms | Observations |
|---|---:|---|---:|
| `runtime-probe` | 17 (four anchor months and the control) | first-use, hot-runtime | 1,020 |
| `monthly-first-use` | 82 | first-use | 2,610 |
| `monthly-hot-runtime` | 82 | hot-runtime | 2,610 |

All stages use the five sentinel cases, the standard fixture and six blocks.
Monthly stages add 150 same-version controls and refuse to start without a
complete, valid probe. Pick one monthly arm after reviewing the probe, on
stability and realism, not on which shows more improvement.

- **First use:** one call after import and input preparation. The
  request cases can finish in well under a millisecond, so expect this arm to
  be noisier there.
- **Hot runtime:** one discarded warmup call, then enough consecutive calls to
  process 32 MiB of fixture. The count depends only on the input, so every
  library does the same work. Freeing earlier results is inside the phase.
- Garbage collection stays on. Prepared inputs are frozen first, so
  collections during the phase do not rescan them.
- Every observation's final output is checked against the reference after timing.

Run with the machine idle, from a normal terminal:

```bash
bash scripts/run-serialization.sh runtime-probe
```

Summarize without running anything (times are per call):

```bash
uv run python -m little_helper.performance.serialization_campaign summary data/benchmark-local/serialization-v1/runtime-probe-run-01
```

A rough guess is 25 to 40 minutes for the probe and one to one and a half hours
for a monthly stage. No timed run has calibrated this. An existing campaign
directory is never overwritten; keep and inspect a partial one.

`serialization_campaign smoke` runs all nine cases in both arms on the oldest
and newest releases with the tiny fixture and discards the timings: 162/162
passed on 2026-12-21.
