"""Schedule, gates and bookkeeping for the JSON campaign; no containers and no real timings."""
import json
from collections import Counter

import pytest

from little_helper.performance import serialization_backend as backend
from little_helper.performance import serialization_campaign as campaign
from little_helper.performance import serialization_worker as worker

PROTOCOL = json.loads(backend.PROTOCOL.read_text())
ENVIRONMENTS = json.loads(backend.LOCK.read_text())["environments"]


def test_schedule_is_balanced_and_reproducible():
    jobs = campaign.plan(PROTOCOL, ENVIRONMENTS, "runtime-probe")
    assert jobs == campaign.plan(PROTOCOL, ENVIRONMENTS, "runtime-probe")
    cells = Counter((j["environment_label"], j["case_id"]) for j in jobs)
    assert set(cells.values()) == {6}
    assert len(cells) == 17 * 5 * 2
    assert len({(j["environment_label"], j["case_id"], j["block"]) for j in jobs}) == len(jobs)
    anchors = {c[:7] for j in jobs for c in j["cutoffs"]}
    assert set(PROTOCOL["calendar"]["anchor_months"]) <= anchors
    orders = [[(j["environment_label"], j["case_id"]) for j in jobs if j["block"] == b] for b in (1, 2)]
    assert orders[0] != orders[1] and sorted(orders[0]) == sorted(orders[1])


def test_monthly_stage_measures_each_release_once_per_block_with_controls():
    jobs = campaign.plan(PROTOCOL, ENVIRONMENTS, "monthly-hot-runtime")
    assert len({j["environment"] for j in jobs}) == 82
    duplicates = {j["environment"] for j in jobs if j["is_duplicate_anchor"]}
    assert duplicates == {"orjson-3.13.0", "ujson-6.1.0", "python-rapidjson-1.26", "msgspec-0.23.0",
                          "stdlib-json-3.11.16"}
    assert {j["runtime_condition"] for j in jobs} == {"hot-runtime"}


def test_repeat_count_depends_only_on_the_input():
    assert worker.iterations_for("first-use", 100, 7) == 1
    assert worker.iterations_for("hot-runtime", 100, 7) == 15
    with pytest.raises(ValueError):
        worker.iterations_for("other", 100, 7)


def test_semantic_digest_ignores_spelling_but_not_values():
    assert worker.semantic_digest(b'{"a":1,"b":"\\u00e9"}\n') == worker.semantic_digest('{"b":"é","a":1}\n'.encode())
    assert worker.semantic_digest([b'{"a":1}']) == worker.semantic_digest([{"a": 1}])
    assert worker.semantic_digest([{"a": 1}]) != worker.semantic_digest([{"a": 1.0}])


@pytest.mark.parametrize("condition", ["first-use", "hot-runtime"])
@pytest.mark.parametrize("case", PROTOCOL["cases"], ids=lambda c: c["id"])
def test_timed_case_checks_its_output(tmp_path, monkeypatch, case, condition):
    monkeypatch.setattr(worker, "verify_thread_affinity", lambda cpus: None)
    monkeypatch.setattr(worker.gc, "freeze", lambda: None)
    calls = []

    def measure(call, threads, phase_hwm):
        return call(), {"wall_ns": 1}

    real = worker.prepare_case

    def counted(*args):
        call, verify, meta = real(*args)
        return (lambda: calls.append(1) or call()), verify, meta

    monkeypatch.setattr(worker, "measure", measure)
    monkeypatch.setattr(worker, "prepare_case", counted)
    backend.write_fixture(tmp_path / "f", PROTOCOL["scales"]["tiny"], PROTOCOL["fixture_seed"])
    protocol = {**PROTOCOL, "design": {"hot_phase_bytes": 30000}}
    request = {"project": "stdlib-json", "case_id": case["id"], "runtime_condition": condition,
               "cpus": [0], "threads": 1}
    result = worker.timed_case(request, protocol, tmp_path / "f")
    assert result["status"] == "valid"
    assert len(calls) == result["iterations"] + (condition == "hot-runtime")


def test_timing_needs_explicit_current_approval(tmp_path):
    digest = backend.sha256(backend.PROTOCOL)
    for approved, execute in ((digest, False), ("0" * 64, True)):
        with pytest.raises(ValueError, match="timing blocked"):
            campaign.run(tmp_path, "runtime-probe", approved, execute)
    with pytest.raises(ValueError, match="valid runtime-probe first"):
        campaign.run(tmp_path, "monthly-first-use", digest, True)


def test_validation_report_must_match_these_images(tmp_path):
    report = {"mode": "validate", "status": "valid", "context_sha256": "c", "images_sha256": "i",
              "fixture_manifest_sha256": "f", "scale": "tiny", "environments": {"a": {"valid": True}}}
    path = tmp_path / "validation.json"
    path.write_text(json.dumps(report))
    campaign.verify_validation(path, "c", "i", "f", "tiny", {"a"})
    for changed in (("x", "i", "f", "tiny", {"a"}), ("c", "x", "f", "tiny", {"a"}), ("c", "i", "x", "tiny", {"a"}),
                    ("c", "i", "f", "standard", {"a"}), ("c", "i", "f", "tiny", {"a", "b"})):
        with pytest.raises(ValueError):
            campaign.verify_validation(path, *changed)


@pytest.fixture
def staged(tmp_path, monkeypatch):
    """A ready campaign directory with the container and host layers replaced."""
    images = {"context_sha256": "c", "images": {e["id"]: {"image_id": "1" * 64, "package": e["package"],
                                                             "version": e["version"]} for e in ENVIRONMENTS}}
    (tmp_path / campaign.IMAGES).write_text(json.dumps(images))
    for scale in ("tiny", "standard"):
        (tmp_path / f"check-03-{scale}").mkdir()
    monkeypatch.setattr(campaign, "verify_images", lambda *a: ({}, images))
    monkeypatch.setattr(campaign, "verify_fixture", lambda *a: "f")
    monkeypatch.setattr(campaign, "verify_validation", lambda *a: None)
    monkeypatch.setattr(campaign, "isolated_podman_env", lambda *a: {})
    monkeypatch.setattr(campaign, "assert_rootless", lambda *a: {})
    monkeypatch.setattr(campaign, "inspect_image", lambda image, env: {"Id": image})
    monkeypatch.setattr(campaign, "check_readiness", lambda *a, **k: {})
    monkeypatch.setattr(campaign, "system_snapshot", lambda *a: {})
    return tmp_path


def fake_worker(image, fixture, scratch, request, timeout, env):
    iterations = 1 if request["runtime_condition"] == "first-use" else 10
    metrics = {"wall_ns": 3000 if iterations == 1 else 10000, "cpu_user_ns": 1000 * iterations, "cpu_system_ns": 0,
               "major_faults": 0}
    return {"version": request["version"], "results": [
        {"status": "valid", "case_id": request["case_id"], "runtime_condition": request["runtime_condition"],
         "iterations": iterations, "input_dataset_sha256": "i", "canonical_output_sha256": "o", "metrics": metrics}]}


def test_campaign_records_every_run_and_summarizes_per_call(staged, monkeypatch):
    monkeypatch.setattr(campaign, "launch_recorded", fake_worker)
    digest = backend.sha256(backend.PROTOCOL)
    output = campaign.run(staged, "runtime-probe", digest, True)
    assert json.loads((output / "summary.json").read_text())["statuses"] == {"valid": 1020}
    report = campaign.summarize(output)
    effects = report["first_use_vs_hot_runtime"]
    assert len(effects) == 17 * 5
    assert all(e["geometric_speedup"] == pytest.approx(3) and e["paired_blocks"] == 6 for e in effects)
    with pytest.raises(FileExistsError):
        campaign.run(staged, "runtime-probe", digest, True)
    campaign.verify_prerequisite(staged, "runtime-probe")
    with (output / "runs.jsonl").open("a") as log:
        log.write("\n")
    with pytest.raises(ValueError, match="raw observations changed"):
        campaign.summarize(output)


def test_campaign_stops_on_infrastructure_failure_and_keeps_the_record(staged, monkeypatch):
    def stuck(*args):
        raise backend.subprocess.TimeoutExpired("podman rm", 30)

    monkeypatch.setattr(backend, "launch", stuck)
    with pytest.raises(SystemExit):
        campaign.run(staged, "runtime-probe", backend.sha256(backend.PROTOCOL), True)
    output = staged / "runtime-probe-run-01"
    assert len((output / "runs.jsonl").read_text().splitlines()) == 1
    with pytest.raises(ValueError, match="valid runtime-probe first"):
        campaign.verify_prerequisite(staged, "runtime-probe")
