"""Metadata-checked candidate binary environments; never install or import packages.

Requires packaging (already present in the development environment) for PEP 508
marker and PEP 440 version checks. This is not verification of wheel contents,
successful import, adapter compatibility, or a container image lock.
"""
from __future__ import annotations

import json
from pathlib import Path

from .releases import artifact, compatible_wheels, file_sha, json_write

PYTHON = "3.11.16"
PANDAS_DEPS = {"python-dateutil": "2.9.0.post0", "six": "1.17.0",
               "pytz": "2025.2", "tzdata": "2025.2"}


def build_lock_candidates(grid_path, metadata_dir, output_path):
    from packaging import __version__ as packaging_version
    from packaging.requirements import Requirement
    from packaging.specifiers import SpecifierSet
    from packaging.utils import canonicalize_name
    from packaging.version import Version

    grid = json.loads(Path(grid_path).read_text())
    root = Path(metadata_dir)
    marker_env = {"implementation_name": "cpython", "implementation_version": PYTHON,
                  "os_name": "posix", "platform_machine": "x86_64", "platform_release": "",
                  "platform_system": "Linux", "platform_version": "", "platform_python_implementation": "CPython",
                  "python_full_version": PYTHON, "python_version": "3.11", "sys_platform": "linux", "extra": ""}
    sources = {}
    environments = []
    index = {}
    def metadata(p, v):
        filename = f"{p}-{v}.json"
        path = root / filename
        obj = json.loads(path.read_text())
        if canonicalize_name(obj["info"]["name"]) != canonicalize_name(p) or Version(obj["info"]["version"]) != Version(v):
            raise ValueError(f"metadata mismatch: {filename}")
        sources[filename] = {"url": f"https://pypi.org/pypi/{p}/{v}/json", "sha256": file_sha(path)}
        return obj
    def candidate(p, v):
        key = (p, v)
        if key not in index:
            obj = metadata(p, v)
            fs = compatible_wheels([f for f in obj["urls"] if not f.get("yanked")])
            if not fs:
                raise ValueError(f"no candidate wheel for {p} {v}")
            index[key] = (obj["info"], artifact(fs[0], p, v))
        return index[key]

    def add(r, numpy_version, bridge=False):
        p, v = r["package"], r["version"]
        pins = {p: v, "numpy": numpy_version, "pyarrow": "18.1.0"}
        if p == "pandas":
            pins.update(PANDAS_DEPS)
        target_artifacts = {a["package"]: a for a in r["wheel_candidates"]}
        if "polars-runtime-32" in target_artifacts:
            pins["polars-runtime-32"] = v
        files = []
        infos = {}
        for package, version in pins.items():
            info, file = candidate(package, version)
            # For the target, preserve the exact cutoff-eligible artifact.
            if package in target_artifacts:
                expected = target_artifacts[package]
                if expected["sha256"] != file["sha256"]:
                    raise ValueError(f"target artifact mismatch for {package} {version}")
                file = expected
            files.append(file)
            infos[canonicalize_name(package)] = info
        normalized_pins = {canonicalize_name(p): Version(v) for p,v in pins.items()}
        checks = []
        for package, info in infos.items():
            if info.get("requires_python") and Version(PYTHON) not in SpecifierSet(info["requires_python"]):
                raise ValueError(f"{package} Python version incompatible")
            for requirement in info.get("requires_dist") or []:
                req = Requirement(requirement)
                if req.marker and not req.marker.evaluate(marker_env):
                    continue
                key = canonicalize_name(req.name)
                if req.url or key not in normalized_pins or normalized_pins[key] not in req.specifier:
                    raise ValueError(f"unfulfilled published requirement for {package}: {requirement}")
                checks.append({"package": package, "requirement": requirement, "pinned": str(normalized_pins[key])})
        for file in files:
            if file.get("requires_python") and Version(PYTHON) not in SpecifierSet(file["requires_python"]):
                raise ValueError(f"artifact Python version incompatible: {file['filename']}")
        environments.append({"id": f"{p}-{v}" + ("-numpy2-bridge" if bridge else ""),
                             "package": p, "version": v, "pilot": r["pilot"] and not bridge,
                             "bridge": bridge, "cutoff_exclusive_utc": r["cutoff_exclusive_utc"],
                             "pins": pins, "artifacts": files, "metadata_requirement_checks": checks,
                             "status": "candidate_not_downloaded_installed_or_import_tested"})
    for r in grid["releases"]:
        if r["status"] != "metadata_candidate":
            raise ValueError("incomplete release candidate: "+str(r))
        add(r, "2.2.6" if r["package"] == "pandas" and Version(r["version"]) >= Version("3.0") else "1.26.4")
        if r["package"] == "pandas" and r["version"] == "2.2.3":
            add(r, "2.2.6", bridge=True)
    json_write(Path(output_path), {"schema_version": 1, "kind": "dataframe_wheel_lock_candidates",
                     "status": "metadata_only", "python": PYTHON, "platform": "Linux glibc x86-64",
                     "note": "Fixed modern dependency cohorts, not historically available environments. Exact wheel URLs/hashes from published metadata; no wheel contents or imports checked. Verify each exact wheel METADATA and RECORD after download; pin interpreter and OCI base image separately.",
                     "release_grid_sha256": file_sha(Path(grid_path)), "packaging_version": packaging_version,
                     "metadata_sources": sources, "environments": environments})
    return environments


def add_lock_parser(commands):
    p = commands.add_parser("wheel-lock-candidates", help="validate published metadata and list exact wheel candidates; no installs")
    p.add_argument("--grid", required=True)
    p.add_argument("--metadata-dir", required=True)
    p.add_argument("--output", required=True, help="new JSON file")
    def command(args):
        envs = build_lock_candidates(args.grid, args.metadata_dir, args.output)
        print(f"{len(envs)} metadata-checked environments; no wheels installed or executed.")
    p.set_defaults(fn=command)
