"""Lock and staging checks only: no containers, downloads or target imports."""
import hashlib
import json

import pytest

from little_helper.performance import serialization_backend as backend
from little_helper.performance import serialization_validate


def test_committed_lock_matches_the_monthly_panel():
    lock = json.loads(backend.LOCK.read_text())
    assert lock == backend.build_lock(backend.PREFERRED)
    counts = {p: sum(e["package"] == p for e in lock["environments"]) for p in (*backend.PROJECTS, backend.CONTROL)}
    assert counts == {"orjson": 36, "ujson": 12, "python-rapidjson": 15, "msgspec": 18, "stdlib-json": 1}
    assert {"orjson-3.8.1", "orjson-3.13.0", "msgspec-0.9.1", "stdlib-json-3.11.16"} < backend.endpoints(lock["environments"])
    assert len(backend.endpoints(lock["environments"])) == 9
    for project in backend.PROJECTS:  # every one of the 50 months is covered exactly once
        months = [c for e in lock["environments"] if e["package"] == project for c in e["cutoffs"]]
        assert len(months) == len(set(months)) == 50


def test_stage_rejects_a_changed_wheel(tmp_path):
    wheel = b"wheel"
    artifact = {"package": "orjson", "version": "1.0", "filename": "orjson-1.0-cp311-cp311-manylinux_2_17_x86_64.whl",
                "sha256": hashlib.sha256(wheel).hexdigest(), "size_bytes": len(wheel)}
    lock = tmp_path / "lock.json"
    lock.write_text(json.dumps({"python": "3.11.16", "environments": [
        {"id": "orjson-1.0", "package": "orjson", "version": "1.0", "artifacts": [artifact]}]}))
    (tmp_path / "verified-wheels.json").write_text(json.dumps({"lock_sha256": backend.sha256(lock)}))
    (tmp_path / "wheels").mkdir()
    path = tmp_path / "wheels" / artifact["filename"]
    path.write_bytes(wheel)
    backend.stage(lock, backend.PROTOCOL, backend.DEFAULT_BASE, tmp_path, tmp_path / "good")
    assert backend.verify_context(tmp_path / "good")["environments"][0]["id"] == "orjson-1.0"
    path.write_bytes(b"other")
    with pytest.raises(ValueError, match="unverified artifact"):
        backend.stage(lock, backend.PROTOCOL, backend.DEFAULT_BASE, tmp_path, tmp_path / "bad")


def test_failed_cases_are_recorded_not_hidden(tmp_path, monkeypatch):
    protocol = json.loads(backend.PROTOCOL.read_text())
    backend.write_fixture(tmp_path / "fixture", protocol["scales"]["tiny"], protocol["fixture_seed"])
    real = serialization_validate.prepare_case

    def broken(project, case, path):
        call, verify, meta = real(project, case, path)
        return (lambda: b"[]") if case["id"] == "catalog-encode" else call, verify, meta

    monkeypatch.setattr(serialization_validate, "prepare_case", broken)
    version = serialization_validate.platform.python_version()
    args = (backend.PROTOCOL, tmp_path / "fixture", "stdlib-json", version)
    report = serialization_validate.validate(*args, collect_errors=True)
    assert report["status"] == "contract_checks_failed"
    assert [c["id"] for c in report["cases"] if c["status"] != "valid"] == ["catalog-encode"]
    with pytest.raises(ValueError):
        serialization_validate.validate(*args)
