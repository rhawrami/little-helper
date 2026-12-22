# Domain expansion: additional software performance panels

2026-12-21. Candidate design, not a selected or frozen sample. See the [performance handoff](performance_handoff.md) for the generated seven-package monthly candidate panel, compatibility limitations, and next execution gates; [input inventory](performance_expansion_inputs.md) records the acquired real datasets and PR metadata. No scientific or serialization timings yet.

Use the same inclusion rule across candidates: widely used open-source
software in a coherent functional domain; identifiable immutable release
or commit history covering the study window; stable task-level API or CLI
semantics; independent correctness acceptance; practical isolated build
and repeatable workloads; more than one project where comparisons are
meaningful. Avoid selecting projects because a known performance jump
occurred. Include regression and failure states. Track effective distinct
releases, not number of carried-forward monthly points.

## Proposed sequencing

| Priority | Domain | Candidates | Why / main limitation |
|---|---|---|---|
| 1 | Serialization | orjson, ujson, python-rapidjson | Small Python wheels, practical API; semantic and interpreter changes |
| 2 | SQL | SQLite, PostgreSQL, existing DuckDB | Natural extension of existing fixture; server vs embedded semantics |
| 3 | Compression | Zstandard, LZ4, libdeflate | Simple objective, quality/time frontier; sparse release cadence |
| 4 | Images | Pillow, OpenCV, libjpeg-turbo | Straightforward real fixtures, but algorithm and image quality variation |
| 5 | Compiler | GCC, LLVM/Clang | High importance, separate build and runtime output measures; heavier toolchain |
| 6 | Media | FFmpeg | Real-world workflows and quality tradeoffs; encoder changes and build flags |
| 7 | HTTP | curl, nginx, HAProxy | Real deployments, concurrency/connection/TLS dependent; isolation harder |

Compression is particularly useful for research design but not the
strongest dense 2025–26 release panel. The
[LZ4 official releases](https://github.com/lz4/lz4/releases) show
long intervals between major changes, and a
[Zstandard release discussion](https://github.com/facebook/zstd/issues/4785)
documents the extended interval since 1.5.7. A flat release-time panel
can mean changes haven't shipped, rather than that development stagnated.
For low-cadence projects, add a **separate** first-parent monthly commit
snapshot arm, sampled before examining performance. Never silently
substitute main-branch builds for shipped releases. More recent releases
than the inspected pages report must be discovered in frozen acquisition.

### 1. Serialization: draft pilot added

See [serialization pilot proposal](serialization_pilot_proposal.md) for
the implemented metadata/fixture/contract preparation. The four-project
JSON basket also includes msgspec; Python stdlib json is a same-interpreter
control. Native environment validation and timing are pending.

Use Python APIs and pinned interpreter; same logical JSON input object
and byte input. Cases: decode request body (small nested dict), decode
large API response (arrays, Unicode), encode inventory/events into
UTF-8, NDJSON batch loop, decode→filter→encode pipeline. Benchmark
a corpus of representative documents separately, not one giant
string. Use public fixtures with provenance such as the example files
from [orjson's benchmark documentation](https://pypi.org/project/orjson/3.10.3/)
and [json_benchmark](https://github.com/TkTech/json_benchmark), and seeded
synthetic request profiles. Gate licenses before redistribution.

Normalize bytes/string output semantics explicitly: include UTF-8
encoding for APIs returning str, compare full semantic round trip using
an independent parser, report bytes, strict Unicode, float limits,
duplicate-key and invalid-JSON handling separately (do not assume
identical semantics). Output compression/formatting, key ordering and
ASCII escaping are explicit contracts. Track latency, documents/s,
MiB/s, bytes produced and memory. Separate tiny-request and bulk cases.
Native API only, no wrapper approximating unavailable capabilities.
The [orjson release history](https://github.com/ijl/orjson/releases)
illustrates active evolution and changing wheel platform baselines;
verify full version availability for CPython just as for dataframe
and scientific pilots.

### 2. Relational databases

Start with SQLite and PostgreSQL, using DuckDB as existing analytical
counterpart. Use the same logical fact/dimension inputs, independent
per-version fresh database builds from fixed fixture, same SQL for
relational task where supported. Single connection read-only analytic:
point lookup, selective range + order + limit, low/high cardinality
aggregation, fact/dimension join and aggregate, window query, larger
report. Pin index set and stats refresh. Allow planner choice; store plans
as diagnostics rather than force a particular implementation. Common
materialized output with explicit order or order-independent digest;
avoid measuring merely first-row delivery. For PostgreSQL use separate
server CPU and client CPU/memory, same socket protocol/client version
within arm, include end-to-end latency; server compute is a secondary
measure. For SQLite use a fixed build and Python client binding or CLI
as its own arm, not a different Python runtime masquerading as SQLite
changes.

Separate write/transaction benchmark: batched ingest, updates/read
transactions using identical commit guarantees. Use fixed journal/WAL
and synchronous/durable configuration; concurrency and contention
separate from single connection. Workload inspiration:
[pgbench](https://www.postgresql.org/docs/17/pgbench.html) and SQLite
[speedtest1](https://sqlite.org/testing.html). Historical database format,
optimizer defaults, JIT and configuration are documented. Test hot
buffers and cold OS page cache separately; never purge caches blindly on
shared machine.

[SQLite release archive](https://sqlite.org/chronology.html) has many
releases in 2025–26 but also backported patch branches.
[PostgreSQL versioning policy](https://www.postgresql.org/support/versioning/)
distinguishes annual major releases from maintenance patches; select
highest released mainline version at each cutoff, not the last patch
by timestamp; preserve fixed-major maintenance arm if useful.

### 3. Compression

Use stable native APIs or equivalent CLI contracts, not a changing
Python wrapper that bundles an unidentified native library. Inspiration:
[lzbench](https://github.com/inikep/lzbench), its in-memory method and
Silesia corpus, and [LZ4 design/benchmarks](https://lz4.org/).
Freeze Silesia file-level data after license review, plus typed tabular
CSV, JSONL and deterministic incompressible input. Include small
independent blocks (4/64 KiB), large whole files, compress/decompress,
and a stream with fixed chunk sizes. Separate standard release binaries
from build-controlled source commits; pin compiler, flags, static/dynamic
linkage and resolved native version. No file-cache issue for in-memory
phase; separate complete disk-to-disk and memory-to-memory phases.

Correctness = exact original bytes after independent decompression,
checksum, exact byte length. Decompression timing must use fixed
reference compressed bytes compatible with each codec/version, plus a
matched same-version roundtrip as secondary. Hold level, dictionary
configuration, frame overhead and thread count explicitly for
within-codec history. Levels of different codecs are not equivalent:
measure full speed/ratio/memory Pareto frontier, report equal size
bands or equal time budget rather than arbitrary default level rankings.
A simulated transfer metric can add compressed bytes/fixed bandwidth
to measured time but is not a network benchmark. Do not report aggregate
speedups that ignore compressed size.

### 4. Images

Native Python Pillow/OpenCV with exact decoded format/layout;
JPEG/PNG decode, resize, crop, compositing, color space conversion,
thumbnail generation, encode. Include varied resolution and contents;
independently check dimensions, output ranges and numerical/pixel
tolerances. Lossless encoding must roundtrip exactly; JPEG compare
same subsampling/settings plus quality-size-time frontier, not exact
bytes across versions. Fixed source libjpeg vs delivered wheel stack
in separate arms. Inspiration [libjpeg-turbo tjbench](https://github.com/libjpeg-turbo/libjpeg-turbo)
and package test fixtures. No assumption that native algorithms use
identical interpolation semantics.

### 5. Compilers

Use a frozen set of real C/C++ programs and headers; [LLVM test suite
documentation](https://llvm.org/docs/TestingGuide.html) explicitly
supports compile and generated-program performance and output checks.
Measure compile/link wall/CPU/RSS separately from output binary size
and execution speed. Fixed language standard, optimization flags,
target ISA, linker/libc and inputs; validate outputs and tests. Separate
debug/sanitizer/optimization arms; compare speed at equivalent output
correctness, undefined behavior excluded. Historical compiler builds
and sysroots are expensive; defer to server or idle time. Sample release
and mainline commits as separate arms.

### 6. Media

FFmpeg transcoding with fixed input clips, resolution, frame count,
pixel format, and qualifying encoder availability. Use fixed codec,
threads, filter pipeline and preset; decode with frozen external
reference decoder. Report bitrate/size, quality (PSNR/SSIM and optional
pinned VMAF), fps, memory, output duration. Fixed quality and fixed
bitrate arms rather than conflating faster lower-quality encode with
improvement. FFmpeg's [FATE](https://ffmpeg.org/fate.html) is regression
coverage, not a homogeneous longitudinal speed series. Keep decoder,
filter and full transcode scopes separate. External codec version is
part of delivered stack; controlled source/backend arm separate.

### 7. Networking

Use local loopback in isolated namespaces and later dedicated two-host
network. Pin client, server, protocol, TLS library/configuration,
message sizes, connections, concurrency, keep-alive and CPU allocation.
Measure request success, bytes, latency distribution and throughput
at fixed offered load and saturation separately. Reject errors and
compare exact response bytes. Avoid internet throughput as a primary
measure; hardware/network path and kernel variance dominate. Do not
run saturation workloads on a working desktop.

## Cross-domain reporting

- Each project/domain has a fixed workload basket, common contract,
  explicit release/commit exposure, quality checks, and missingness.
- For lossy systems and approximate methods, compare quality-constrained
  runtime; keep quality and memory as separate outcomes and expose
  tradeoffs. No single cross-domain performance number until domains,
  projects and workload weights are frozen independently of results.
- Select initial candidates from existing census metadata or independently
  documented usage criteria; record non-inclusion reasons and readiness
  before collecting timing. The priority above is engineering sequence,
  not a ranking by results or preselected final research sample.
- Do not execute on a busy workstation; stage metadata and small
  correctness code, leave wheel acquisition/build and timed worker
  runs until machine readiness.
