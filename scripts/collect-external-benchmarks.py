#!/usr/bin/env python3
"""Fetch the frozen public benchmark snapshot; no benchmarks are executed."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PLAN = ROOT / "config/benchmarks/external-snapshot-2026-12-21.json"


def check(path, item):
    if not path.is_file():
        return None
    size = path.stat().st_size
    if size == 0 or (item.get("expected_bytes") is not None and size != item["expected_bytes"]):
        return None
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if item.get("expected_sha256") and digest != item["expected_sha256"]:
        return None
    return {"bytes": size, "sha256": digest, "retrieved_at": datetime.fromtimestamp(
        path.stat().st_mtime, timezone.utc).isoformat()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=PLAN)
    parser.add_argument("--root", type=Path, default=ROOT / "data/raw/external-benchmarks")
    parser.add_argument("--manifest", type=Path, default=ROOT / "data/manifests/external-benchmarks-2026-12-21.json")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--inventory-only", action="store_true", help="Hash existing files; do not fetch missing files")
    args = parser.parse_args()
    items = json.loads(args.plan.read_text())

    def collect(item):
        path = args.root / item["path"]
        result = check(path, item)
        error = None
        if not result and not args.inventory_only:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".download")
            proc = subprocess.run(["curl", "-fLsS", "--retry", "1", "--max-time", "300",
                                   "-o", str(tmp), item["url"]], capture_output=True, text=True)
            if proc.returncode == 0 and check(tmp, item):
                tmp.replace(path)
                result = check(path, item)
            else:
                error = proc.stderr.strip() or "size or checksum mismatch"
                tmp.unlink(missing_ok=True)
        print(item["path"], "ok" if result else "missing", flush=True)
        return {**item, "status": "ok" if result else "missing",
                **(result or {}), **({"error": error} if error else {})}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        rows = list(pool.map(collect, items))
    args.manifest.parent.mkdir(parents=True, exist_ok=True)
    args.manifest.write_text(json.dumps(rows, indent=2) + "\n")
    missing = sum(r["status"] != "ok" for r in rows)
    print(f"{len(rows)-missing}/{len(rows)} artifacts verified; {missing} missing")
    return int(missing > 0)


if __name__ == "__main__":
    raise SystemExit(main())
