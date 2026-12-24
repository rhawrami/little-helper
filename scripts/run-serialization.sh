#!/usr/bin/env bash
# Run one approved JSON timing stage. Leave the machine idle until it finishes.
set -euo pipefail
if [[ $# != 1 ]]; then
    echo "Usage: $0 {runtime-probe|monthly-first-use|monthly-hot-runtime}" >&2
    exit 2
fi
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# The protocol this script was reviewed with. A changed protocol is refused.
APPROVED=3aaa70830e80acd471a03eda63c668b243921d0579bf5845e247422219740307
uv run python -m little_helper.performance.serialization_campaign run "$1" --execute --approve-protocol-sha256 "$APPROVED"
