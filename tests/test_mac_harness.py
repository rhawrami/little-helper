"""Mac cohort bookkeeping and gates; no downloads and no real timings."""
import json
import platform
from collections import Counter

import pytest

from little_helper.performance import df_artifacts, df_metrics, mac_harness as mac, mac_lock, mac_metrics
from little_helper.performance.package_panel import wheel_candidates
from little_helper.performance.releases import cutoff_time

PROTOCOL = mac.load_protocol()
on_mac = pytest.mark.skipif(platform.system() != "Darwin" or platform.machine() != "arm64",
                            reason="uses Apple silicon kernel counters or sandbox-exec")


def jobs_for(stage_id):
    return mac.plan(PROTOCOL, mac.stage_spec(PROTOCOL, stage_id))


@pytest.mark.parametrize("suite", mac.LOCKS)
def test_lock_keeps_the_desktop_versions_and_months(suite):
    desktop = {e["id"]: e for e in json.loads(mac.DESKTOP_LOCKS[suite].read_text())["environments"]}
    lock = mac.load_lock(suite)
    assert {e["id"] for e in lock["environments"]} | {e["id"] for e in lock["unavailable"]} == set(desktop)
    rank = mac_lock.mac_rank(PROTOCOL["macos_wheel_tag"])
    for e in lock["environments"]:
        source = desktop[e["id"]]
        assert (e["pins"], e["cutoffs"]) == (source["pins"], source["cutoffs"])
        assert [(a["package"], a["version"]) for a in e["artifacts"]] == [
            (a["package"], a["version"]) for a in source["artifacts"]]
        for a in e["artifacts"]:
            assert rank(a["filename"]) is not None
            assert a["filename"].endswith("any.whl") or "arm64" in a["filename"] or "universal2" in a["filename"]


def test_only_the_five_known_releases_are_missing():
    missing = [e for suite in mac.LOCKS for e in mac.load_lock(suite)["unavailable"]]
    assert {e["id"] for e in missing} == {f"python-rapidjson-1.{n}" for n in range(9, 14)}
    assert {e["status"] for e in missing} == {"environment_unavailable"}


def test_wheel_rank_rejects_other_machines():
    rank = mac_lock.mac_rank((27, 0))
    assert rank("a-1-cp311-cp311-macosx_14_0_arm64.whl") < rank("a-1-cp311-cp311-macosx_11_0_arm64.whl")
    assert rank("a-1-py3-none-any.whl") is not None
    for name in ("a-1-cp311-cp311-macosx_10_9_x86_64.whl", "a-1-cp311-cp311-manylinux_2_17_x86_64.whl",
                 "a-1-cp313-cp313-macosx_11_0_arm64.whl", "a-1-cp311-cp311-macosx_28_0_arm64.whl", "a-1.tar.gz"):
        assert rank(name) is None
    assert mac_lock.mac_rank((11, 0))("a-1-cp311-cp311-macosx_14_0_arm64.whl") is None


def test_desktop_wheel_defaults_are_unchanged():
    def file(tag):
        return {"filename": f"a-1.0-cp311-cp311-{tag}.whl", "upload_time_iso_8601": "2024-01-01T00:00:00Z"}
    files = [file("macosx_11_0_arm64"), file("manylinux_2_17_x86_64")]
    pick = lambda **k: [f["filename"] for f in wheel_candidates(files, cutoff_time("2025-01-01"), "3.11.16", **k)]
    assert pick() == ["a-1.0-cp311-cp311-manylinux_2_17_x86_64.whl"]
    assert pick(platforms=mac_lock.platforms((27, 0))) == ["a-1.0-cp311-cp311-macosx_11_0_arm64.whl"]
    env = {"id": "a", "pins": {"a": "1.0"}, "artifacts": [{"filename": "a"}]}
    reports = {"a": {"requires_python": None, "requires_dist": ['b; sys_platform == "darwin"']}}
    df_artifacts.verify_requirements(env, reports, "3.11.16")
    with pytest.raises(ValueError, match="unsatisfied"):
        df_artifacts.verify_requirements(env, reports, "3.11.16", mac_lock.MARKERS)


def test_schedule_is_the_desktops_order_minus_what_macos_cannot_run():
    counts = {s["id"]: len(jobs_for(s["id"])[0]) for s in PROTOCOL["stages"]}
    assert counts == {"dataframe-monthly": 1998, "json-runtime-probe": 960, "dataframe-runtime-probe": 432,
                      "json-monthly-first-use": 2460, "json-monthly-hot-runtime": 2460,
                      "dataframe-expanded-first-use": 702, "dataframe-expanded-hot-runtime": 702}
    jobs, desktop = jobs_for("dataframe-monthly")
    source = mac.BENCHMARKS / "dataframe-monthly" / "protocol.json"
    original = list(mac.dataframe_plan.plan(*mac.dataframe_plan.load_protocol(source), "monthly"))
    assert desktop == len(original)
    key = lambda j: (j["block"], j["environment_label"], j["case_id"])
    assert [key(j) for j in jobs] == [key(j) for j in original]
    assert sum(j["is_duplicate_anchor"] for j in jobs) == 54
    assert not {j["case_id"] for s in PROTOCOL["stages"] for j in jobs_for(s["id"])[0]} & set(PROTOCOL["excluded_cases"])
    for stage in counts:
        cells = Counter((j["environment_label"], j["case_id"]) for j in jobs_for(stage)[0])
        assert set(cells.values()) == {6}


def test_requests_carry_the_desktop_conditions():
    stage = mac.stage_spec(PROTOCOL, "dataframe-runtime-probe")
    job = next(j for j in jobs_for(stage["id"])[0] if j["runtime_condition"] == "hot-runtime")
    environment = {"package": job["package"], "version": job["version"], "pins": {}}
    request, timeout = mac.make_request(PROTOCOL, stage, environment, "f", "measure", [job["case_id"]], job)
    assert (request["runtime_conditions"], request["cache"], request["threads"], timeout) == (["hot-runtime"], job["cache"], 1, 120)
    assert "memory_cap_bytes" not in request  # never claim a limit macOS does not enforce


def test_timing_needs_execute_and_the_current_digest(tmp_path):
    digest = mac.sha256(mac.PROTOCOL)
    for approved, execute in ((digest, False), ("0" * 64, True)):
        with pytest.raises(ValueError, match="timing blocked"):
            mac.run(tmp_path, "dataframe-monthly", approved, execute)
    with pytest.raises(ValueError, match="valid json-runtime-probe first"):
        mac.run(tmp_path, "json-monthly-first-use", digest, True)


def test_correctness_report_must_match_exact_inputs(tmp_path):
    stage = mac.stage_spec(PROTOCOL, "dataframe-monthly")
    with pytest.raises(ValueError, match="no valid correctness report"):
        mac.verify_check(tmp_path, stage, "tiny", {}, {})
    path = mac.check_path(tmp_path, stage, "tiny")
    path.mkdir(parents=True)
    (path / "validation.json").write_text(json.dumps({"status": "valid", "cells": {"a": ["c"]}, "app_sha256": "x"}))
    mac.verify_check(tmp_path, stage, "tiny", {"app_sha256": "x"}, {"a": ["c"]})
    for expected, cells in (({"app_sha256": "y"}, {"a": ["c"]}), ({"app_sha256": "x"}, {"a": ["c", "d"]})):
        with pytest.raises(ValueError, match="no valid correctness report"):
            mac.verify_check(tmp_path, stage, "tiny", expected, cells)


def test_json_fixture_matches_the_desktop_and_a_change_is_caught(tmp_path):
    protocol = json.loads((mac.BENCHMARKS / "serialization-pilot" / "protocol.json").read_text())
    path = tmp_path / "f"
    mac.write_fixture(path, protocol["scales"]["tiny"], protocol["fixture_seed"])
    assert mac.compare_fixture(path, "serialization", "tiny") == []
    (path / "events.ndjson").write_bytes(b"{}")
    (path / "catalog.json").unlink()
    assert mac.compare_fixture(path, "serialization", "tiny") == ["catalog.json", "events.ndjson"]


def test_readiness_reports_each_problem():
    good = {"ac_power": True, "low_power_mode": False, "thermal_pressure_level": 0, "cpu_busy_fraction": .02,
            "available_gib": 8, "swap_pages": 0}
    limits = PROTOCOL["readiness"]
    assert mac.problems(good, limits) == []
    for change in ({"ac_power": False}, {"low_power_mode": True}, {"thermal_pressure_level": 1},
                   {"cpu_busy_fraction": .5}, {"available_gib": 1}, {"swap_pages": 1}):
        assert len(mac.problems({**good, **change}, limits)) == 1


def test_macos_tool_output_parsing():
    vm = mac.parse_vm_stat('Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:   65536.\n'
                           'Pages inactive:  65536.\nPages speculative: 0.\n"Translation faults": 9.\nSwapins: 5.\nSwapouts: 7.\n')
    assert vm == {"available_gib": 2.0, "swapins": 5, "swapouts": 7}
    assert mac.parse_idle("CPU usage: 9% user, 9% sys, 10.0% idle\nCPU usage: 1% user, 1% sys, 98.0% idle") == pytest.approx(.98)


def test_stability_summary():
    def row(block, ns, level=0, swapouts=0):
        metrics = {"wall_ns": ns, "p_core_cycle_fraction": 1.0, "cpu_core_equivalents": .5,
                   "process_peak_rss_bytes_lifetime_through_phase": 2**30}
        result = {"status": "valid", "input_dataset_sha256": "i", "canonical_output_sha256": "o", "metrics": metrics}
        return {"environment_label": "a", "case_id": "c", "block": block, "status": "valid", "worker": {"results": [result]},
                "host_before": {"thermal_pressure_level": 0, "swapouts": 0},
                "host_after": {"thermal_pressure_level": level, "swapouts": swapouts}}
    out = mac.quality([row(1, 100), row(2, 110, level=1), row(3, 120, swapouts=4)], PROTOCOL["diagnostic_flags"])
    assert out["last_block_over_first"] == pytest.approx(1.2)
    assert (out["runs_with_thermal_pressure"], out["runs_with_swapping"], out["runs_descheduled"],
            out["runs_mostly_off_fast_cores"]) == (1, 1, 3, 0)


@pytest.fixture
def ready(tmp_path, monkeypatch):
    """A prepared root with the machine, environments and workers replaced."""
    state = {"thermal_pressure_level": 0, "swapouts": 0, "ac_power": True}
    for suite in mac.LOCKS:
        (tmp_path / suite).mkdir()
        (tmp_path / suite / "environments.json").write_text("{}")
    environments = {suite: {e["id"]: e for e in mac.load_lock(suite)["environments"]} for suite in mac.LOCKS}
    monkeypatch.setattr(mac, "load_environments", lambda root, suite: environments[suite])
    monkeypatch.setattr(mac, "verified_fixture", lambda *a: "f")
    monkeypatch.setattr(mac, "verify_check", lambda *a: None)
    monkeypatch.setattr(mac, "readiness", lambda *a: [{"problems": []}])
    monkeypatch.setattr(mac, "host", lambda: {})
    monkeypatch.setattr(mac, "snapshot", lambda: dict(state))
    monkeypatch.setattr(mac.subprocess, "Popen", lambda *a: type("P", (), {"terminate": lambda self: None})())
    return tmp_path, state


def fake_launch(root, app, suite, eid, fixture, scratch, request, timeout):
    condition = request.get("runtime_condition") or (request.get("runtime_conditions") or [None])[0]
    metrics = {"wall_ns": 1000, "cpu_user_ns": 1000, "cpu_system_ns": 0, "major_faults": 0, "p_core_cycle_fraction": 1.0,
               "cpu_core_equivalents": 1.0, "process_peak_rss_bytes_lifetime_through_phase": 1}
    result = {"status": "valid", "case_id": request.get("case_id") or request["cases"][0], "runtime_condition": condition,
              "iterations": 1, "input_dataset_sha256": "i", "canonical_output_sha256": "o", "metrics": metrics,
              "cache_state_before": {"verified": True, "state": request.get("cache")}}
    return {"project": request["project"], "version": request["version"], "results": [result]}


@pytest.mark.parametrize("stage", ["dataframe-monthly", "json-runtime-probe"])
def test_campaign_records_every_run_and_reports(ready, monkeypatch, stage):
    root, _ = ready
    monkeypatch.setattr(mac, "launch", fake_launch)
    digest = mac.sha256(mac.PROTOCOL)
    output = mac.run(root, stage, digest, True)
    planned = len(jobs_for(stage)[0])
    out = mac.report(output)
    assert out["statuses"] == {"valid": planned} and out["stability"]["valid"] == planned
    assert out["stability"]["last_block_over_first"] == pytest.approx(1)
    if stage == "dataframe-monthly":
        assert [a["geometric_speedup"] for a in out["aa_controls"]] == [pytest.approx(1)] * 9
    with pytest.raises(FileExistsError):
        mac.run(root, stage, digest, True)
    with (output / "runs.jsonl").open("a") as log:
        log.write("\n")
    with pytest.raises(ValueError, match="raw observations changed"):
        mac.report(output)


def test_campaign_stops_and_keeps_the_record_when_power_is_lost(ready, monkeypatch):
    root, state = ready
    state["ac_power"] = False
    monkeypatch.setattr(mac, "launch", fake_launch)
    with pytest.raises(SystemExit, match="mains power lost"):
        mac.run(root, "json-runtime-probe", mac.sha256(mac.PROTOCOL), True)
    output = root / "runs" / "json-runtime-probe-run-01"
    assert len((output / "runs.jsonl").read_text().splitlines()) == 1
    with pytest.raises(ValueError, match="valid json-runtime-probe first"):
        mac.run(root, "json-monthly-first-use", mac.sha256(mac.PROTOCOL), True)


def test_campaign_refuses_a_machine_that_is_not_ready(ready, monkeypatch):
    root, _ = ready
    monkeypatch.setattr(mac, "readiness", lambda *a: [{"problems": ["not on mains power"]}])
    with pytest.raises(SystemExit, match="nothing was timed"):
        mac.run(root, "dataframe-monthly", mac.sha256(mac.PROTOCOL), True)
    assert not (root / "runs").exists()


@on_mac
def test_measure_wraps_only_the_call_and_reads_native_counters():
    calls = []
    result, metrics = mac_metrics.measure(lambda: calls.append(1) or sum(range(200_000)), 1, phase_hwm=True)
    assert result == sum(range(200_000)) and calls == [1]
    assert metrics["wall_ns"] > 0 and metrics["instructions"] > 200_000
    assert 0 <= metrics["p_core_cycle_fraction"] <= 1
    assert metrics["p_core_instructions"] <= metrics["instructions"]
    # ru_maxrss is bytes here; a kilobyte mistake would report many gigabytes.
    assert metrics["rss_baseline_bytes"] / 2 < metrics["process_peak_rss_bytes_lifetime_through_phase"] < 2**34
    assert set(mac_metrics.usage()) == set(df_metrics.usage())


@on_mac
def test_sandbox_blocks_network_home_and_outside_writes(tmp_path):
    import subprocess
    import sys
    scratch, secret = tmp_path / "scratch", tmp_path / "outside.txt"
    scratch.mkdir()
    code = f"""
import os, socket
from pathlib import Path
def blocked(action):
    try: action()
    except OSError: return True
    return False
Path({str(scratch / 'ok')!r}).write_text('x')
assert blocked(lambda: Path({str(secret)!r}).write_text('x'))
assert blocked(lambda: socket.create_connection(('127.0.0.1', 9), 1)) and blocked(lambda: socket.socket().bind(('127.0.0.1', 0)))
assert blocked(lambda: os.listdir({str(mac.Path.home())!r}))
"""
    profile = mac.sandbox_profile((sys.base_prefix, sys.prefix), scratch)
    subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, sys.executable, "-I", "-c", code], check=True, cwd=scratch)
    assert not secret.exists()


def test_extension_covers_every_monthly_release_warmed_up(monkeypatch):
    monkeypatch.setattr(mac, "PROTOCOL", mac.CONFIG / "protocol-extension.json")
    protocol = mac.load_protocol()
    seen = {}
    for stage in protocol["stages"]:
        jobs, _ = mac.plan(protocol, stage)
        assert len({j["environment"] for j in jobs}) == 108
        assert {j["runtime_condition"] for j in jobs} == {"hot-runtime"}
        seen[stage["id"]] = len(jobs)
    assert seen == {"dataframe-monthly-hot-query": 1332, "dataframe-monthly-hot-parquet": 666}
