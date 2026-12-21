#!/usr/bin/env bash
# One explicitly authorized local workflow; no timings until all gates succeed.
set -euo pipefail
if [[ "${1:-}" != "--execute" || "$#" != 1 ]]; then
    echo "Usage: bash scripts/run-dataframe-monthly.sh --execute" >&2
    exit 2
fi
cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT=data/benchmark-local/dataframe-v1
CONF=config/benchmarks/dataframe-monthly
PROTOCOL="$CONF/protocol.json"
EXPECTED=784269bb58279e905d754910280e3d5a5d8dab870e4c64d85cbe72d6daf8d1f4
CONTEXT="$ROOT/image-context-monthly"
IMAGES="$ROOT/images-monthly.json"
TINY="$ROOT/validate-monthly-tiny"
FULL="$ROOT/validate-monthly-1m"
OUT="$ROOT/monthly-run-01"

# Fail closed if someone edited the agreed campaign after the command was prepared.
actual=$(sha256sum "$PROTOCOL" | cut -d' ' -f1)
if [[ "$actual" != "$EXPECTED" ]]; then
    echo "Monthly protocol changed; review and authorize its new digest first." >&2
    exit 1
fi
if [[ -e "$OUT" ]]; then
    echo "Campaign output already exists: $OUT. Preserve it and review before attempting another run." >&2
    exit 1
fi
if [[ ! -f "$CONTEXT/context.json" ]]; then
    echo "Missing staged monthly context. Acquire/stage the exact artifacts before running." >&2
    exit 1
fi

# Use only the existing project's dedicated rootless Podman store and pinned base.
# The backend checks label/context provenance and resumes successful partial builds.
if [[ ! -f "$IMAGES" ]]; then
    echo "=== 1/4: Build 108 offline release environments ==="
    uv run lh bench dataframe-build-images --context "$CONTEXT" --output "$IMAGES"
fi

validate() {
    local output=$1 fixture=$2
    shift 2
    if [[ -e "$output" ]]; then
        # Never overwrite or silently accept a failed/partial validation.
        uv run python -c 'import json,sys; from pathlib import Path
p=Path(sys.argv[1])/"validation.json"
if not p.is_file() or json.loads(p.read_text()).get("status")!="valid":
    raise SystemExit(f"Existing correctness report failed or incomplete: {p}; preserve it and inspect before retrying")
print(f"Reusing successful correctness report: {p}")' "$output"
        return
    fi
    uv run lh bench dataframe-validate \
        --protocol "$PROTOCOL" --context "$CONTEXT" --images "$IMAGES" \
        --fixture "$fixture" --stage monthly --cpus 0 --output "$output" "$@"
}
echo "=== 2/4: All 108 releases, three cases each, tiny fixture (untimed) ==="
validate "$TINY" "$ROOT/fixture-tiny" --tiny
echo "=== 3/4: All 108 releases, three cases each, 1M fixture (untimed) ==="
validate "$FULL" "$ROOT/fixture-1m"
echo "=== 4/4: Readiness gate, then 1,998 randomized timed observations ==="
uv run lh bench dataframe-run \
    --protocol "$PROTOCOL" --context "$CONTEXT" --images "$IMAGES" \
    --fixture "$ROOT/fixture-1m" --stage monthly --cpus 0 \
    --validation "$FULL/validation.json" --tiny-fixture "$ROOT/fixture-tiny" \
    --tiny-validation "$TINY/validation.json" --output "$OUT" \
    --approve-protocol-sha256 "$EXPECTED" --execute
echo "Monthly campaign completed: $OUT/summary.json"
