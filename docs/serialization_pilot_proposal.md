# Longitudinal serialization pilot

2026-12-21. Draft preparation, no locked environments, timed campaign or
target-package imports. Complements the dataframe and scientific computing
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
full collection. A control/phase conditioning probe, actual image
builds, untimed all-native tiny + standard qualification, resource
binding, frozen plan and explicit ready approval are outstanding.

## Implemented preparation

- `config/benchmarks/serialization-pilot/protocol-draft.json`
- `src/little_helper/performance/serialization_plan.py`
- `src/little_helper/performance/serialization_cases.py`
- `src/little_helper/performance/serialization_validate.py`
- `tests/test_serialization_preparation.py`

Fixture-only command, separate from release selection/timing:

```bash
.venv/bin/python -m little_helper.performance.serialization_cases \
  --protocol config/benchmarks/serialization-pilot/protocol-draft.json \
  --scale tiny --output data/benchmark-local/serialization-v1/fixture-tiny --generate
```

An isolated target environment with an independently verified wheel
and access to the module and fixture can run
`python -m little_helper.performance.serialization_validate --protocol PATH --fixture PATH --project PACKAGE --expected-version VERSION --output PATH`.
The report records protocol/fixture hashes, Python and installed
distribution version plus exact per-case checks. It is deliberately
not a timing authorization or full resource/isolation validation.
No timed entry point yet.

Twenty-one lightweight tests passed: synthetic dates and cutoff/wheel
missingness, deduplication, manifest reproducibility, nine all-tiny
stdlib task checks, strict reference/NDJSON and mutation-sensitive
semantics, fake adapter byte normalization and untimed report/version
mismatch. No actual third-party package native tests yet; packages not
installed in orchestrator and no downloads/installs/builds performed.
