"""Apple silicon wheels for the releases the desktop already selected. Offline.

Versions, months and dependency pins come from the desktop's locks. Only the file
for each pinned version changes; a release without one is recorded, never replaced.
"""
from __future__ import annotations

import json
from pathlib import Path

from packaging.tags import compatible_tags, cpython_tags, mac_platforms
from packaging.utils import parse_wheel_filename

from .df_artifacts import sha256
from .package_panel import wheel_candidates
from .releases import artifact, cutoff_time

PYTHON = "3.11.16"
METADATA_DATE = "2026-12-23"
MARKERS = {"platform_machine": "arm64", "platform_system": "Darwin", "sys_platform": "darwin"}


def platforms(macos):
    return tuple(mac_platforms(tuple(macos), "arm64"))


def mac_rank(macos):
    """Installer preference order for a wheel file name, or None if it cannot run here."""
    tags = [*cpython_tags((3, 11), platforms=platforms(macos)),
            *compatible_tags((3, 11), interpreter="cp311", platforms=platforms(macos))]
    order = {tag: i for i, tag in reversed(list(enumerate(tags)))}

    def rank(filename):
        if not filename.endswith(".whl"):
            return None
        return min((order[t] for t in parse_wheel_filename(filename)[3] if t in order), default=None)
    return rank


def mac_artifact(files, package, version, cutoff, macos):
    """Best native wheel published before the release was selected, else any later one, flagged."""
    for when, late in ((cutoff, False), (METADATA_DATE, True)):
        found = wheel_candidates(files, cutoff_time(when), PYTHON, platforms(macos))
        # Rosetta is ruled out: a universal2 wheel holds native arm64 code, an x86-64 one does not.
        if found:
            return {**artifact(found[0], package, version), **({"published_after_first_cutoff": True} if late else {})}
    return None


def build(desktop_lock, metadata, macos):
    lock = json.loads(Path(desktop_lock).read_text())
    releases = {}

    def files(package, version):
        if package not in releases:
            releases[package] = json.loads((Path(metadata) / f"{package}.json").read_text())["releases"]
        return releases[package].get(version, [])

    environments, unavailable = [], []
    for env in lock["environments"]:
        first = min(env["cutoffs"], default=METADATA_DATE)
        artifacts, missing = [], []
        for desktop in env["artifacts"]:
            package, version = desktop["package"], desktop["version"]
            # Dependencies are fixed modern pins on both machines, so no cutoff applies to them.
            focal = package in (env["package"], "polars-runtime-32")
            found = mac_artifact(files(package, version), package, version, first if focal else METADATA_DATE, macos)
            (artifacts if found else missing).append(found or f"{package} {version}")
        common = {k: env[k] for k in ("id", "package", "version", "pilot", "bridge", "pins", "cutoffs")}
        if missing:
            unavailable.append({**common, "status": "environment_unavailable", "missing_wheels": missing})
        else:
            environments.append({**common, "artifacts": artifacts})
    used = {a["package"] for e in environments for a in e["artifacts"]}
    return {"schema_version": 1, "kind": "macos_arm64_wheel_lock", "python": lock["python"],
            "platform": f"macOS arm64, wheel tags up to {macos[0]}.{macos[1]}",
            "desktop_lock_sha256": sha256(desktop_lock),
            "metadata_sha256": {p: sha256(Path(metadata) / f"{p}.json") for p in sorted(used)},
            "environments": environments, "unavailable": unavailable}
