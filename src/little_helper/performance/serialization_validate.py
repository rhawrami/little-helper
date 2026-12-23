"""Standalone untimed JSON contract check for one prepared environment.

Not a timing gate: resource isolation, wheel lock, host readiness and
complete validation provenance must be checked by the future runner.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
from pathlib import Path

from .serialization_cases import PROJECTS, prepare_case


def installed_version(project):
    return platform.python_version() if project == "stdlib-json" else importlib.metadata.version(project)


def validate(protocol_path, fixture_path, project, expected_version, collect_errors=False):
    """Raise on the first bad case, or with collect_errors record every failure."""
    protocol_path, fixture_path = Path(protocol_path), Path(fixture_path)
    protocol_raw = protocol_path.read_bytes()
    manifest_raw = (fixture_path / "manifest.json").read_bytes()
    protocol = json.loads(protocol_raw)
    actual = installed_version(project)
    if actual != expected_version:
        raise ValueError(f"version mismatch: expected {expected_version}, found {actual}")
    results = []
    for case in protocol["cases"]:
        try:
            call, verify, meta = prepare_case(project, case, fixture_path)
            results.append({"id": case["id"], "status": "valid", "fixture_sha256": meta["sha256"],
                            **verify(call())})
            verify(call())  # the warmed-up arm repeats calls on the same inputs
        except Exception as exc:
            if not collect_errors:
                raise
            results.append({"id": case["id"], "status": "failed",
                            "error": f"{type(exc).__name__}: {exc}"[:500]})
    failed = any(r["status"] != "valid" for r in results)
    return {"status": "contract_checks_failed" if failed else "contract_checks_only_not_timing_authorization", "project": project,
            "version": actual, "python": platform.python_version(),
            "protocol_sha256": hashlib.sha256(protocol_raw).hexdigest(),
            "fixture_manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
            "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--project", choices=(*PROJECTS, "stdlib-json"), required=True)
    parser.add_argument("--expected-version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = validate(args.protocol, args.fixture, args.project, args.expected_version)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")
    print(f"Untimed contract checks valid: {len(result['cases'])} cases. No timed workers launched.")


if __name__ == "__main__":
    main()
