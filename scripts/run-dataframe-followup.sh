#!/usr/bin/env bash
# Explicitly separate correctness validation from authorized timed execution.
# Never automatically selects a conditioning arm or starts a subsequent stage.
set -euo pipefail
if [[ $# != 2 || ( "$1" != "--validate" && "$1" != "--execute" ) ]]; then
    echo "Usage: $0 {--validate|--execute} {runtime-probe|expanded-first-use|expanded-hot-runtime|expanded-5m-first-use|expanded-5m-hot-runtime}" >&2
    exit 2
fi
MODE=$1
STAGE=$2
case "$STAGE" in
    runtime-probe|expanded-first-use|expanded-hot-runtime) SCALE=1m;;
    expanded-5m-first-use|expanded-5m-hot-runtime) SCALE=5m;;
    *) echo "Unknown follow-up stage: $STAGE" >&2; exit 2;;
esac
cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT=data/benchmark-local/dataframe-v1
CONF=config/benchmarks/dataframe-followup
PROTOCOL="$CONF/protocol.json"
EXPECTED=25a9829b9db8ffd6b50eda19c827cd58be03f796c696695200c4f04715dbf7de
CONTEXT="$ROOT/image-context-followup"
IMAGES="$ROOT/images-followup.json"
TINY="$ROOT/validate-followup-$STAGE-tiny"
FULL="$ROOT/validate-followup-$STAGE-$SCALE"
OUT="$ROOT/followup-$STAGE-run-01"
if [[ "$(sha256sum "$PROTOCOL" | cut -d' ' -f1)" != "$EXPECTED" ]]; then
    echo "Frozen follow-up protocol has changed; review and authorize a new digest." >&2; exit 1
fi
if [[ "$MODE" == "--execute" && -e "$OUT" ]]; then
    echo "Preserve the existing campaign rather than append or overwrite: $OUT" >&2; exit 1
fi
if [[ "$MODE" == "--execute" && "$STAGE" != "runtime-probe" ]]; then
    uv run python -c 'import json,sys;from pathlib import Path
p=Path(sys.argv[1]); s=json.loads(p.read_text())
if s.get("planned")!=432 or s.get("observed")!=432 or s.get("statuses")!={"valid":432}:
    raise SystemExit("Review a complete valid runtime-probe before executing an expanded stage.")' "$ROOT/followup-runtime-probe-run-01/summary.json"
fi
if [[ ! -f "$CONTEXT/context.json" ]]; then
    echo "Stage the new offline context first: uv run python scripts/prepare-dataframe-followup.py" >&2; exit 1
fi
if [[ ! -f "$IMAGES" ]]; then
    uv run lh bench dataframe-build-images --context "$CONTEXT" --output "$IMAGES"
fi
validate() {
    local output=$1 fixture=$2
    shift 2
    if [[ -e "$output" ]]; then
        uv run python -c 'import sys
from pathlib import Path
from little_helper.performance.dataframe_plan import load_protocol,runtime_conditions
from little_helper.performance.df_backend import stage_cells,verify_validation
from little_helper.performance.df_artifacts import sha256
output,fixture,protocol_path,images,stage,tiny=sys.argv[1:]
p=Path(output)/"validation.json"
if not p.is_file():
    raise SystemExit(f"Preserve and inspect incomplete validation: {p}")
protocol,grid=load_protocol(protocol_path)
spec=next(s for s in protocol["stages"] if s["id"]==stage)
cases={c["id"]:c["cache"] for c in protocol["cases"]}
cells=stage_cells(protocol,grid,stage)
need_cold=not tiny and any(cases[c]=="cold-file" for cs in cells.values() for c in cs)
verify_validation(p,protocol_path,images,sha256(Path(fixture)/"manifest.json"),[0],stage,cells,need_cold,bool(tiny),runtime_conditions(spec),cases)
print(f"Reusing exactly matching successful validation: {p}")' "$output" "$fixture" "$PROTOCOL" "$IMAGES" "$STAGE" "${1:-}"
        return
    fi
    uv run lh bench dataframe-validate --protocol "$PROTOCOL" --context "$CONTEXT" --images "$IMAGES" \
        --fixture "$fixture" --stage "$STAGE" --cpus 0 --output "$output" "$@"
}
validate "$TINY" "$ROOT/fixture-tiny" --tiny
validate "$FULL" "$ROOT/fixture-$SCALE"
if [[ "$MODE" == "--validate" ]]; then
    echo "Untimed validation complete. No timed workers launched."
    exit 0
fi
uv run lh bench dataframe-run --protocol "$PROTOCOL" --context "$CONTEXT" --images "$IMAGES" \
    --fixture "$ROOT/fixture-$SCALE" --stage "$STAGE" --cpus 0 \
    --validation "$FULL/validation.json" --tiny-fixture "$ROOT/fixture-tiny" \
    --tiny-validation "$TINY/validation.json" --output "$OUT" \
    --approve-protocol-sha256 "$EXPECTED" --execute
echo "Follow-up campaign completed: $OUT/summary.json"
